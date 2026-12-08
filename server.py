"""DFR Manager — local single-user case desk (NEW-32: formerly "DFR Manager Beta").

Runs on this computer only. No accounts, no cloud, no shared server.
"""
from __future__ import annotations

import hashlib
import html
import hmac
import importlib.util
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
import zipfile
from io import BytesIO
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import openpyxl

import dfrstats
import item_text  # NEW-117
import fpr_export
import report_engine as _report_engine
import report_photos
import thumbs
import upgrade_safety as upgrade
from acquisition_import import parse_extraction, decode_text, log_text as clean_log_text
from axiom_html_report import expand_media_tags, parse_axiom_report
from cellebrite_report import CellebriteReportError, parse_cellebrite_report  # NEW-76
import window_state  # NEW-77
from magnet_artifacts import lookup_artifact, write_artifact_paragraphs
from report_engine import (
    default_flow,
    ensure_templates,
    list_templates,
    paragraph_catalog,
    revert_paragraphs,
    save_paragraph,
    suggested_template,
    template_tags,
    report_warnings,
    write_report,
)

APP_NAME = "DFR Manager"  # NEW-32: "Beta" dropped from the name; the version is shown in its place
APP_VERSION = "1.0.34"  # NEW-144, NEW-145, NEW-146, NEW-147 release (schema 28: case_status_audit, the case close / reopen history). Earlier: 1.0.33 was NEW-76, 136, 137, 143 (schema 27 unchanged: acquisitions log_file / log_source, the imaging log link); 1.0.31 was NEW-131..135 (schema 26: evidence no_exam, No Exam Conducted); 1.0.30 was NEW-129..130 (schema 25 unchanged: custody form files deleted / renamed on the Files tab, logged; Title Case labels); 1.0.29 was NEW-123..128 (schema 25: custody corrections log); 1.0.28 was NEW-118..122 (schema 24: extraction source media merged into the item's Hard drive model / serial); 1.0.27 was NEW-113..117 (schema 23: item import log); NEW-112 release (Excel evidence list: a sheet per DFR year; no schema change; 1.0.25 was NEW-110/111, schema 22: custody transaction id; single custody transaction form, synced Excel evidence list; 1.0.24 was NEW-104..109, schema 21: passcode history, extraction source media model / serial; case file folder picker, dashboard month stats, compact item panel columns, full Details; 1.0.23 was NEW-99..103: item panel Details per device type, fixed top buttons, Exam tab, collapsible linked Legal Docs sets, TX1 / FTK Imager / X-Ways named extraction software; no schema change; 1.0.22 was NEW-98, compact spacing; 1.0.21 was NEW-97, schema 20: linked search warrant sets, Documents folder layout; 1.0.20 was NEW-94..96, schema 19: item folder names; 1.0.19 was NEW-93, the UI redesign, schema 18 unchanged; 1.0.18 was NEW-89..92: schema 18 case templates, pre-write check, global search, shortcuts; 1.0.17 was NEW-85..88) (1.0.14 was NEW-71..75, 1.0.13 was NEW-61..70, 1.0.12 was NEW-59/60, 1.0.11 was NEW-57/58, 1.0.10 was NEW-56, 1.0.9 was NEW-52..55, 1.0.8 was NEW-48..51, 1.0.7 was NEW-47, 1.0.6 was NEW-45/46, 1.0.5 was NEW-40..44, 1.0.4 was NEW-39, 1.0.3 was NEW-38, 1.0.2 was NEW-37, 1.0.1 was NEW-36) (NEW-33: 1.0.0 was the first release under the new name); update packages must be newer
APP_TITLE = f"{APP_NAME} {APP_VERSION}"
# NEW-33: every install is new, so no earlier per-user folder name is looked for (data: %LOCALAPPDATA%\DFR Manager).
PREVIOUS_NAMES = ()
# NEW-33: update packages carry the id "DFR Manager". Packages with the old "DFR Manager Beta" id (versions 1.30.x)
# are refused, so a pre-release build can never be installed over 1.0.0 as if it were newer.
PACKAGE_ID = "DFR Manager"
PACKAGE_IDS = (PACKAGE_ID,)
HOST = "127.0.0.1"
PORT = 8766
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
    BUNDLE = Path(sys._MEIPASS)
else:
    ROOT = Path(__file__).resolve().parent
    BUNDLE = ROOT
WEB = BUNDLE / "web"
FONTS = BUNDLE / "fonts"
# NEW-30: data lives outside the program folder (per-user, writable): %LOCALAPPDATA%\DFR Manager on Windows.
# DFR_DATA_DIR or a portable.txt beside the program override it. Importing this module changes nothing on disk;
# main() calls prepare_data_dir(), which also adopts a legacy <program>\data folder on the first run.
DATA, DATA_KIND = upgrade.data_dir_choice(APP_NAME, ROOT, previous_names=PREVIOUS_NAMES, db_name="dfr_manager.db")
DB_PATH = DATA / "dfr_manager.db"
STARTUP_ERROR = ""
# Per-run token. index.html carries it; every state-changing request must echo it
# in X-DFR-Token, so other web sites open in the browser cannot drive this desk.
SESSION_TOKEN = secrets.token_urlsafe(32)
LOGO_PATH = DATA / "agency-logo"
PID_PATH = DATA / "server.pid"


def use_data_dir(folder: Path, kind: str = "override"):
    global DATA, DATA_KIND, DB_PATH, LOGO_PATH, PID_PATH
    close_db()
    DATA, DATA_KIND = Path(folder), kind
    DB_PATH, LOGO_PATH, PID_PATH = DATA / "dfr_manager.db", DATA / "agency-logo", DATA / "server.pid"


def legacy_program_data() -> list:
    """Old <program>\\data folders under an earlier product name beside this program (NEW-32). NEW-33: every install
    is new and PREVIOUS_NAMES is empty, so this finds nothing; kept so a rename can reuse it."""
    found = []
    for name in PREVIOUS_NAMES:
        for folder in (ROOT.parent / name / "data", ROOT / name / "data"):
            if folder.resolve() != (ROOT / "data").resolve() and folder not in found:
                found.append(folder)
    return found


def prepare_data_dir():
    folder, kind = upgrade.resolve_data_dir(APP_NAME, ROOT, "dfr_manager.db", previous_names=PREVIOUS_NAMES, extra_legacy=legacy_program_data())
    use_data_dir(folder, kind)
    return folder, kind


# Edited report wording follows the data folder (it used to be <program>/data/paragraphs.json).
_report_engine.paragraphs_path = lambda: (DATA.mkdir(parents=True, exist_ok=True), DATA / "paragraphs.json")[1]

CRIMES = [
    "Aggravated Assault / Battery",
    "Aiding & Abetting / Accessory",
    "Arson",
    "Assault / Battery",
    "Assault w/ deadly weapon",
    "Attempted Murder",
    "Auto theft",
    "Bank Robbery",
    "Bomb Threats",
    "Bribery",
    "Burglary",
    "Check Larceny",
    "Child Abandonment",
    "Child Abuse",
    "Child Exploitation",
    "Child Pornography",
    "Commitment",
    "Computer Crime",
    "Conspiracy",
    "Credit / Debit Card Fraud",
    "Criminal Contempt",
    "CSAM (Child Sexual Abuse Materials)",
    "Cyber Bullying",
    "Cyber Fraud Task Force",
    "Cyber Stalking",
    "Cyber Threats",
    "Distracted / Reckless Driver",
    "Disorderly Conduct",
    "Disturbing the Peace",
    "Domestic Violence",
    "Drugs",
    "DUI / DWI",
    "Elder abuse",
    "Embezzlement",
    "Extortion",
    "False ID",
    "False Imprisonment",
    "Financial Schemes",
    "Firearms Violation",
    "Fraud Cyber",
    "Fraud General",
    "Fugitive",
    "Harassment",
    "Hate Crimes",
    "Homicide",
    "Human Trafficking",
    "Identity Theft",
    "Illegal gambling",
    "Indecent Exposure",
    "Insurance Fraud",
    "Kidnapping",
    "Lewd & Lascivious Acts",
    "Manslaughter: Involuntary",
    "Manslaughter: Voluntary",
    "Money Laundering",
    "Murder",
    "Network Intrusion",
    "Non Check Forgery",
    "Perjury",
    "Police Involved Shooting",
    "Probation Violation",
    "Prostitution",
    "Public Corruption",
    "Public Intoxication",
    "Racketeering / RICO",
    "Rape",
    "Robbery",
    "Securities Fraud",
    "Sexual Assault",
    "Shoplifting",
    "Skimming",
    "Smuggling",
    "Solicitation",
    "Solicitation of a Minor",
    "Stalking",
    "Suicide",
    "Suspicious Death",
    "Suspicious Circumstances - Criminal Act to be Determined",
    "Tax Evasion / Fraud",
    "Theft / Larceny",
    "Vehicle Forensics",
    "Vandalism",
    "Voyeurism",
    "White Collar Crimes",
    "Wire Fraud",
]
# NEW-36: "Loose Drive" is now Storage Device > Device type "Loose Hard Drive" (migration 11 converts old items).
EVIDENCE_TYPES = ["Etech", "CPU", "Storage Device", "SW Data", "Other"]
STORAGE_TYPES = ["Loose Hard Drive", "External Hard Drive", "USB Flash Drive", "Memory Card", "Other"]
CONDITIONS = ["Good", "Scratched / Cracked", "Severely Cracked", "Not Working"]  # NEW-36: Mobile device condition
YES_NO_BLANK = ["", "Yes", "No"]
# NEW-36: Legal Docs tab. Record type -> subfolder of the case folder.
LEGAL_TYPES = {
    "Search Warrant Affidavit": "Search Warrants",
    "Search Warrant": "Search Warrants",
    "Verified Inventory": "Search Warrants",
    "Search Warrant Return": "Search Warrants",
    "Subpoena": "Subpoenas",
    "Consent To Search Form": "Consent To Search Forms",
}
DEFAULT_CASE_TEMPLATE = "[year4][seq4][suffix]"  # NEW-36: 20260001NR (NR = Narrative Report)
DEFAULT_CASE_SUFFIX = "NR"
LEGAL = ["Consent", "SW", "Implied Consent", "Parole", "Preserved GK"]
PRIORITIES = ["Low", "Normal", "High", "Critical"]
CASE_STATUSES = ["Open", "Closed"]  # NEW-50 (1.0.8): "On hold" is retired; such cases are Open (migration 15)
RETIRED_CASE_STATUSES = {"on hold", "on-hold", "onhold", "hold"}  # NEW-50: spellings an older desk, backup or client may still send


def case_status(value) -> str:
    """NEW-50: the stored case status for a submitted value. A retired 'On hold' (any case or spacing) is Open, so an older
    client, form or backup that still sends it keeps working; anything else is returned as it came and is checked as before."""
    text = str(value or "").strip()
    if not text or " ".join(text.split()).casefold() in RETIRED_CASE_STATUSES:
        return "Open"
    return text
ROLES = ["Investigator", "Assisting"]
DEFAULT_TITLES = [
    {"title": "Police Officer", "abbr": "Off."},
    {"title": "Officer", "abbr": "Off."},
    {"title": "Trooper", "abbr": "Tpr."},
    {"title": "Deputy Sheriff", "abbr": "Dep."},
    {"title": "Deputy", "abbr": "Dep."},
    {"title": "Corporal", "abbr": "Cpl."},
    {"title": "Sergeant", "abbr": "Sgt."},
    {"title": "Lieutenant", "abbr": "Lt."},
    {"title": "Captain", "abbr": "Capt."},
    {"title": "Major", "abbr": "Maj."},
    {"title": "Inspector", "abbr": "Insp."},
    {"title": "Colonel", "abbr": "Col."},
    {"title": "Deputy Chief", "abbr": "Dep. Chief"},
    {"title": "Assistant Chief", "abbr": "Asst. Chief"},
    {"title": "Chief of Police", "abbr": "Chief"},
    {"title": "Undersheriff", "abbr": "Undersheriff"},
    {"title": "Sheriff", "abbr": "Sheriff"},
    {"title": "Director", "abbr": "Dir."},
    {"title": "Assistant Director", "abbr": "Asst. Dir."},
    {"title": "Deputy US Marshal", "abbr": "Dep. USM"},
    {"title": "Deputy U.S. Marshal", "abbr": "Dep. USM"},
    {"title": "US Marshal", "abbr": "USM"},
    {"title": "U.S. Marshal", "abbr": "USM"},
    {"title": "Detective", "abbr": "Det."},
    {"title": "Investigator", "abbr": "Inv."},
    {"title": "Special Agent", "abbr": "SA"},
    {"title": "Supervisory Special Agent", "abbr": "SSA"},
    {"title": "Assistant Special Agent in Charge", "abbr": "ASAC"},
    {"title": "Special Agent in Charge", "abbr": "SAC"},
    {"title": "Inspector General", "abbr": "IG"},
    {"title": "Criminal Intelligence Analyst", "abbr": "Analyst"},
    {"title": "School Resource Officer", "abbr": "SRO"},
]
DEFAULT_AGENCIES = [
    {"title": "Federal Bureau of Investigation", "abbr": "FBI", "akas": []},
    {"title": "Drug Enforcement Administration", "abbr": "DEA", "akas": []},
    {"title": "Bureau of Alcohol, Tobacco, Firearms and Explosives", "abbr": "ATF", "akas": []},
    {"title": "US Marshals Service", "abbr": "USMS", "akas": ["U.S. Marshals Service", "United States Marshals Service", "Marshalls Service"]},
    {"title": "US Secret Service", "abbr": "USSS", "akas": ["U.S. Secret Service", "United States Secret Service", "United State's Secret Service", "Secret Service"]},
    {"title": "US Customs and Border Protection", "abbr": "CBP", "akas": ["U.S. Customs and Border Protection", "Customs", "Customs and Border Protection", "Customs and Border Patrol"]},
    {"title": "US Immigration and Customs Enforcement", "abbr": "ICE", "akas": ["U.S. Immigration and Customs Enforcement", "Immigration and Customs Enforcement"]},
    {"title": "Department of Homeland Security", "abbr": "DHS", "akas": ["Homeland Security"]},
    {"title": "Department of Corrections", "abbr": "DOC", "akas": []},
    {"title": "Bureau of Indian Affairs", "abbr": "BIA", "akas": []},
]
STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut",
    "Delaware", "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa",
    "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan",
    "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire",
    "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Ohio",
    "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota",
    "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington", "West Virginia",
    "Wisconsin", "Wyoming", "District of Columbia",
]

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cases (
  id INTEGER PRIMARY KEY,
  case_number TEXT UNIQUE NOT NULL,
  title TEXT DEFAULT '',
  status TEXT DEFAULT 'Open',
  priority TEXT DEFAULT 'Normal',
  examiner TEXT DEFAULT '',
  examiner_role TEXT DEFAULT 'Assisting',
  request_agency TEXT DEFAULT '',
  request_city TEXT DEFAULT '',
  request_officer_title TEXT DEFAULT '',
  request_officer_name TEXT DEFAULT '',
  phone TEXT DEFAULT '',
  email TEXT DEFAULT '',
  request_date TEXT,
  crime TEXT DEFAULT '',
  exam_notes TEXT DEFAULT '',
  created TEXT NOT NULL,
  updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
  id INTEGER PRIMARY KEY,
  case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  evidence_number TEXT UNIQUE NOT NULL,
  year INTEGER NOT NULL,
  seq INTEGER NOT NULL,
  evidence_type TEXT DEFAULT 'Etech',
  other_type TEXT DEFAULT '',
  icac TEXT DEFAULT 'No',
  exam_complete INTEGER DEFAULT 0,
  priority TEXT DEFAULT 'Normal',
  owner TEXT DEFAULT '',
  legal TEXT DEFAULT '',
  warrant_limited TEXT DEFAULT 'No',
  warrant_start TEXT,
  warrant_end TEXT,
  make TEXT DEFAULT '',
  model TEXT DEFAULT '',
  color TEXT DEFAULT '',
  phone_number TEXT DEFAULT '',
  serial TEXT DEFAULT '',
  imei TEXT DEFAULT '',
  volume TEXT DEFAULT '',
  scale TEXT DEFAULT 'GB',
  display_name TEXT DEFAULT '',
  account_identifier TEXT DEFAULT '',
  memory_card TEXT DEFAULT '',
  card_make TEXT DEFAULT '',
  card_capacity TEXT DEFAULT '',
  sim_card TEXT DEFAULT '',
  iccid TEXT DEFAULT '',
  carrier TEXT DEFAULT '',
  os_version TEXT DEFAULT '',
  airplane_mode TEXT DEFAULT '',
  password TEXT DEFAULT '',
  brute_force TEXT DEFAULT '',
  device_type TEXT DEFAULT '',
  install_date TEXT,
  recovered TEXT DEFAULT 'No',
  encrypted TEXT DEFAULT 'No',
  encrypt_password TEXT DEFAULT '',
  provider TEXT DEFAULT '',
  account_owner TEXT DEFAULT '',
  decrypt_password TEXT DEFAULT '',
  received_from TEXT DEFAULT '',
  received_by TEXT DEFAULT '',
  notes TEXT DEFAULT '',
  checklist_platform TEXT DEFAULT '',
  checklist_json TEXT DEFAULT '[]',
  exam_json TEXT DEFAULT '{}',
  status TEXT DEFAULT 'Open',
  created TEXT NOT NULL,
  updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drives (
  id INTEGER PRIMARY KEY,
  evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
  make TEXT DEFAULT '',
  model TEXT DEFAULT '',
  serial TEXT DEFAULT '',
  volume TEXT DEFAULT '',
  scale TEXT DEFAULT 'GB',
  encrypted TEXT DEFAULT 'No',
  password TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS acquisitions (
  id INTEGER PRIMARY KEY,
  evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
  acquire_date TEXT,
  software TEXT DEFAULT '',
  software_version TEXT DEFAULT '',
  volume TEXT DEFAULT '',
  scale TEXT DEFAULT 'GB',
  original_path TEXT DEFAULT '',
  working_path TEXT DEFAULT '',
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS custody (
  id INTEGER PRIMARY KEY,
  evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
  action TEXT DEFAULT '',
  from_person TEXT DEFAULT '',
  to_person TEXT DEFAULT '',
  at TEXT,
  notes TEXT DEFAULT '',
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  case_id INTEGER REFERENCES cases(id) ON DELETE CASCADE,
  evidence_id INTEGER REFERENCES evidence(id) ON DELETE SET NULL,
  filename TEXT NOT NULL,
  path TEXT NOT NULL,
  size INTEGER DEFAULT 0,
  kind TEXT DEFAULT 'file',
  uploaded TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audits (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  scope TEXT DEFAULT 'evidence',
  status TEXT DEFAULT 'Open',
  notes TEXT DEFAULT '',
  started TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_items (
  id INTEGER PRIMARY KEY,
  audit_id INTEGER NOT NULL REFERENCES audits(id) ON DELETE CASCADE,
  evidence_id INTEGER,
  expected TEXT DEFAULT '',
  found TEXT DEFAULT '',
  notes TEXT DEFAULT ''
);
"""


def now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


def parse_date(value) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    months = {name.lower(): index for index, name in enumerate(
        ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"], 1
    )}
    months.update({name[:3]: index for name, index in months.items()})
    def build(year: int, month: int, day: int) -> str:
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            raise ValueError(f"{value} is not a real date. Check the month and day.") from None

    iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?", raw)
    if iso:
        return build(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
    written = re.match(r"^(?:[A-Za-z]+,\s*)?([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})$", raw)
    if written and written.group(1).lower() in months:
        return build(int(written.group(3)), months[written.group(1).lower()], int(written.group(2)))
    for sep in ("/", "-", "."):
        parts = [part.strip() for part in raw.split(sep)]
        if len(parts) != 3 or not all(part.isdigit() for part in parts) or len(parts[2]) not in (2, 4):
            continue
        month, day, year = (int(part) for part in parts)
        if year < 100:
            # Two-digit years: up to next year means 20xx, anything later means 19xx (99 -> 1999).
            pivot = (date.today().year + 1) % 100
            year += 2000 if year <= pivot else 1900
        return build(year, month, day)
    raise ValueError(f"Date must look like 1/5/26, 01/05/2026, 1-5-26, or 2026-01-05. Got {value}.")


def check_choice(label: str, value, allowed: list) -> None:
    if value not in allowed:
        raise ValueError(f"{label} must be one of: {', '.join(allowed)}.")


REPORT_KINDS = ["mobile_full", "mobile_portable", "pc_full", "pc_portable", "warrant"]


def today() -> str:
    return date.today().isoformat()


VOLUME_RE = re.compile(r"^\s*(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d*\.?\d+)\s*(KB|MB|GB|TB)?\s*$", re.I)
SCALE_TO_GB = {"KB": 1 / 1024 ** 2, "MB": 1 / 1024, "GB": 1, "TB": 1024}


def clean_volume(value, scale="GB", label="Volume") -> tuple[str, str]:
    """Return (number text, scale). Accepts 64, 1,000, 1.5 and 64GB; rejects anything else."""
    text = str(value or "").strip()
    scale = (scale or "GB").upper()
    if not text:
        return "", scale
    match = VOLUME_RE.match(text)
    if not match:
        raise ValueError(f"{label} must be a number, like 64 or 1.5. Got {text}.")
    return match.group(1).replace(",", ""), (match.group(2) or scale).upper()


AXIOM_REPORT_SUFFIXES = (".html", ".htm", ".xml")


def scan_axiom(raw_path, evidence_type) -> dict:
    """Read Axiom report: the artifacts of an AXIOM HTML report, XML export or export folder (picked with Choose file)."""
    device_class = "computer" if (evidence_type or "") in {"CPU", "Storage Device", "Loose Drive"} else "warrant" if evidence_type == "SW Data" else "mobile"
    scan = Path(raw_path or "").expanduser()
    if not str(raw_path or "").strip() or not scan.exists():
        raise ValueError("Choose the AXIOM report (Report.html or .xml) or its export folder.")
    if scan.is_file() and scan.suffix.lower() not in AXIOM_REPORT_SUFFIXES:
        raise ValueError("That is not an AXIOM report. Choose Report.html, an .xml export, or the export folder.")
    try:
        result = parse_axiom_report(str(scan), device_class=device_class)
    except PermissionError as exc:
        raise ValueError(f"Could not read part of that folder (permission denied): {exc.filename or exc}") from None
    matched = result.get("matched") or []
    categories: dict[str, list[str]] = {}
    for name in matched:
        info = lookup_artifact(name, sources=result.get("sources") or {}) or {}
        category = info.get("category") or "Other"
        categories.setdefault(category, []).append(name)
    return {
        "matched": matched,
        "subtags": result.get("subtags") or [],
        "sources": result.get("sources") or {},
        "report_tags": result.get("report_tags") or {},
        "tag_counts": result.get("tag_counts") or {},
        "categories": categories,
        "unmatched": result.get("unmatched_artifacts") or [],
        "version": result.get("axiom_version") or "",
        "path": result.get("report_path") or "",
    }


def scan_dropped_axiom(spool: Path, filename: str, evidence_type: str) -> dict:
    """NEW-65: an AXIOM report file dropped on the Read Axiom report zone. The browser sends the file's contents (never
    its location), so it is read from a private temporary copy under its own name with exactly the reader Choose file
    uses, and the copy is removed. Only one .html / .htm / .xml file; the page refuses anything else before sending.
    A Report.html that only links to its Resources folder (a frameset) cannot be read on its own: the message says to
    use Choose file (which reads the folder next to it) or drop the Export.xml."""
    name = safe_name(Path(filename or "").name, 150) if filename else ""
    if not name or Path(name).suffix.lower() not in AXIOM_REPORT_SUFFIXES:
        raise ValueError(f"{name or 'That file'} is not an AXIOM report. Drop the report's Report.html (or other .html) or its Export.xml.")
    work = spool.parent / f"axiom-{secrets.token_hex(6)}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        copy = work / name
        shutil.copyfile(spool, copy)
        try:
            result = scan_axiom(str(copy), evidence_type)
        except ValueError as exc:
            from axiom_html_report import _looks_like_frameset, _read_text
            if Path(name).suffix.lower() in (".html", ".htm") and _looks_like_frameset(_read_text(copy)):
                raise ValueError(f"{name} only links to the report's Resources folder, which a dropped file does not bring along. "
                                 "Use Choose file and pick it where it is, or drop the report's Export.xml.") from None
            raise ValueError(f"{name}: {exc}") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)
    result["path"] = name
    result["dropped"] = True
    return result


def scan_cellebrite(raw_path, display: str | None = None) -> dict:
    """NEW-76: Read Cellebrite report (Choose file / Choose folder): the artifact types, counts and tags of a
    Physical Analyzer / Reader report (.ufdr, report.xml, .xlsx, .html, .pdf) or a portable case folder."""
    try:
        result = parse_cellebrite_report(str(raw_path or ""), display)
    except PermissionError as exc:
        raise ValueError(f"Could not read that report (permission denied): {exc.filename or exc}") from None
    except CellebriteReportError:
        raise
    except (OSError, RuntimeError, ValueError, EOFError) as exc:
        raise ValueError(f"Could not read that Cellebrite report ({exc.__class__.__name__}: {exc}).") from None
    return result


def scan_dropped_cellebrite(spool: Path, filename: str) -> dict:
    """NEW-76: a Cellebrite report dropped on the zone, read from the received copy (as NEW-65 does for AXIOM) and removed."""
    name = safe_name(Path(filename or "").name, 150) if filename else ""
    if not name or Path(name).suffix.lower() not in CELLEBRITE_SUFFIXES:
        raise ValueError(f"{name or 'That file'} is not a Cellebrite report. Drop a .ufdr, report.xml, Excel (.xlsx), HTML or PDF report.")
    work = spool.parent / f"cellebrite-{secrets.token_hex(6)}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        copy = work / name
        try:
            os.link(spool, copy)  # a .ufdr can be gigabytes: no second copy when the spool is on the same disk
        except OSError:
            shutil.copyfile(spool, copy)
        result = scan_cellebrite(str(copy), name)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    result["path"] = name
    result["dropped"] = True
    return result


CELLEBRITE_SUFFIXES = (".ufdr", ".xml", ".xlsx", ".html", ".htm", ".pdf", ".ufd", ".ufdx", ".zip")


def clean_location(value) -> str:
    """NEW-67: a typed or pasted folder location; Explorer's 'Copy as path' quotes are dropped."""
    return str(value or "").strip().strip('"').strip()


def extraction_list(conn, evidence_id: int) -> list:
    """NEW-68: an item's extractions in the order they were made (extraction date, then the order entered)."""
    rows = conn.execute("SELECT * FROM acquisitions WHERE evidence_id = ? ORDER BY id", (evidence_id,)).fetchall()
    return sorted(rows, key=lambda acq: ((acq["acquire_date"] or "")[:10] or "9999", acq["id"]))  # stored ISO


# NEW-118 (1.0.28): the source media model / serial an imaging log names are the item's own Hard drive fields, not a
# second copy. A computer (CPU) keeps them on its first drive (Edit item > Hard drive > Drive model / Drive serial); a
# storage device is the media itself, so its own Model / Serial. An extraction only keeps its own media_model /
# media_serial when the item already has a different value there (never overwritten silently; logged to
# media-sync.log) or when the item type has no such field (phones, Other). The page always shows the item's value.
MEDIA_FIELDS = (("media_model", "model"), ("media_serial", "serial"))


def media_target(evidence_type: str) -> str:
    """'drive' (CPU: the first drive row), 'item' (Storage Device: the item's own model / serial) or '' (no such field)."""
    return "drive" if evidence_type == "CPU" else "item" if evidence_type in ("Storage Device", "Loose Drive") else ""


def _media_norm(value) -> str:
    return " ".join(str(value or "").split()).casefold()


def _media_same(value, current, make="") -> bool:
    """The same drive: equal ignoring case and spacing, or the log's 'Brand Model' against the item's make + model."""
    a, b = _media_norm(value), _media_norm(current)
    return bool(a) and (a == b or (bool(make) and a == _media_norm(f"{make} {current}")))


def media_target_values(conn, evidence) -> dict:
    """The item's Hard drive model / serial for the extraction cards: {"kind", "model", "serial", "make"}."""
    kind = media_target(evidence["evidence_type"] or "")
    if kind == "drive":
        drive = conn.execute("SELECT * FROM drives WHERE evidence_id = ? ORDER BY id LIMIT 1", (evidence["id"],)).fetchone()
        return {"kind": kind, "model": drive["model"] if drive else "", "serial": drive["serial"] if drive else "", "make": drive["make"] if drive else ""}
    if kind == "item":
        return {"kind": kind, "model": evidence["model"] or "", "serial": evidence["serial"] or "", "make": evidence["make"] or ""}
    return {"kind": "", "model": "", "serial": "", "make": ""}


def log_media_sync(entry: dict) -> None:
    """NEW-118: one line per source media value kept on the extraction because the item already had a different one."""
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "media-sync.log", "a", encoding="utf-8") as log:
            log.write(json.dumps(dict({"at": now()}, **entry), ensure_ascii=False) + "\n")
    except OSError:
        pass


def link_media(conn, acq_id: int, values: dict, edit: bool = False) -> None:
    """NEW-118: store an extraction's source media model / serial (only the keys given) in the item's Hard drive fields.
    A new extraction (edit=False) fills blanks only: a value the item already has differently stays on the item and the
    log's value is kept on the extraction (and logged). Editing (edit=True) the linked value edits the item's field;
    editing a kept (different) value edits the extraction's copy, merged into the item when it now matches or the item
    field is blank."""
    acq = conn.execute("SELECT * FROM acquisitions WHERE id = ?", (acq_id,)).fetchone()
    evidence = conn.execute("SELECT * FROM evidence WHERE id = ?", (acq["evidence_id"],)).fetchone() if acq else None
    if not evidence:
        return
    kind = media_target(evidence["evidence_type"] or "")
    for key, field in MEDIA_FIELDS:
        if key not in values:
            continue
        value = " ".join(str(values.get(key) or "").split())
        if not kind:
            conn.execute(f"UPDATE acquisitions SET {key} = ? WHERE id = ?", (value, acq_id))
            continue
        target = media_target_values(conn, evidence)
        current, own = target[field], (acq[key] or "").strip()
        kept = bool(own) and bool(current) and not _media_same(own, current, target["make"])
        if edit and not kept:
            store, own_after = value, ""
        elif not value:
            store, own_after = None, ""
        elif not current:
            store, own_after = value, ""
        elif _media_same(value, current, target["make"]):
            store, own_after = None, ""
        else:
            store, own_after = None, value
            if not edit:
                log_media_sync({"evidence_id": evidence["id"], "evidence_number": evidence["evidence_number"], "acquisition_id": acq_id,
                                "field": field, "item_value": current, "extraction_value": value, "kept": "item value; extraction keeps its own"})
        if store is not None and store != current:
            if kind == "item":
                conn.execute(f"UPDATE evidence SET {field} = ? WHERE id = ?", (store, evidence["id"]))
            else:
                drive = conn.execute("SELECT id FROM drives WHERE evidence_id = ? ORDER BY id LIMIT 1", (evidence["id"],)).fetchone()
                if drive:
                    conn.execute(f"UPDATE drives SET {field} = ? WHERE id = ?", (store, drive["id"]))
                elif store:
                    conn.execute(f"INSERT INTO drives(evidence_id, {field}) VALUES(?, ?)", (evidence["id"], store))
            evidence = conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence["id"],)).fetchone()
        conn.execute(f"UPDATE acquisitions SET {key} = ? WHERE id = ?", (own_after, acq_id))


def media_view(conn, evidence, acquisitions: list) -> None:
    """NEW-118: each extraction card shows the item's Hard drive model / serial (one field). media_own_* is the
    extraction's own kept value when it differs from the item's; media_linked names where the value lives."""
    target = media_target_values(conn, evidence)
    for acq in acquisitions:
        acq["media_linked"] = target["kind"]
        for key, field in MEDIA_FIELDS:
            own = (acq.get(key) or "").strip()
            acq[key.replace("media_", "media_own_")] = own
            acq[key.replace("media_", "item_drive_")] = target[field]
            if target["kind"] and not own:
                acq[key] = target[field]


def effective_volume(conn, row) -> tuple[str, str]:
    """Volume used for stats and exports. A CPU with no item volume counts its drives."""
    volume = str(row["volume"] or "").strip()
    if volume:
        return volume, (row["scale"] or "GB")
    if (row["evidence_type"] or "") != "CPU":
        return "", (row["scale"] or "GB")
    total = 0.0
    found = False
    for drive in conn.execute("SELECT volume, scale FROM drives WHERE evidence_id = ?", (row["id"],)):
        try:
            amount, scale = clean_volume(drive["volume"], drive["scale"])
        except ValueError:
            continue
        if amount:
            found = True
            total += float(amount) * SCALE_TO_GB.get(scale, 1)
    if not found:
        return "", "GB"
    text = f"{total:.2f}".rstrip("0").rstrip(".")
    return text, "GB"


_db_lock = threading.Lock()
_db = None


class NotFound(Exception):
    """An id in the request does not exist (answered with 404)."""


class OutsideCase(Exception):
    """NEW-126: a file outside the case folder is never opened from the Files tab."""


class MissingPackage(Exception):
    """An optional Python package is not installed (answered with 503 and how to install it)."""


REPORTLAB_MISSING = ("Chain of custody PDF printing needs the reportlab package. "
                     "Close the desk, then from the program folder run: python -m pip install -r requirements.txt")


def custody_pdf_ready() -> bool:
    try:
        return importlib.util.find_spec("reportlab") is not None
    except (ImportError, ValueError):
        return False


def custody_pdf_builder():
    """custody_pdf needs reportlab, so it loads on first print: the desk still starts without it."""
    try:
        from custody_pdf import build_custody_pdf
    except ImportError as exc:
        raise MissingPackage(REPORTLAB_MISSING) from exc
    return build_custody_pdf


def transaction_pdf_builder():
    """NEW-110: the single custody transaction form (reportlab, loaded on first print)."""
    try:
        from custody_pdf import build_transaction_pdf
    except ImportError as exc:
        raise MissingPackage(REPORTLAB_MISSING) from exc
    return build_transaction_pdf


REPORT_WARNINGS: dict[str, list] = {"last": []}
EXPORT_NOTES: dict[str, list] = {"fpr": []}


def check_paragraph(text: str) -> None:
    from paragraphs_manager import validate_paragraph_text, paragraph_tokens
    if not text.strip():
        raise ValueError("Paragraph text cannot be empty. Use Revert to restore the original wording.")
    problems = validate_paragraph_text(text)
    if problems:
        raise ValueError(" ".join(problems))
    from report_engine import token_data
    from paragraphs_defaults import DEFAULT_PARAGRAPHS
    known = set(token_data({}, {}, {}, {}, {}).keys())
    for texts in DEFAULT_PARAGRAPHS.values():
        for value in texts.values():
            known.update(paragraph_tokens(value))
    unknown = sorted({name for name in paragraph_tokens(text) if name not in known})
    if unknown:
        raise ValueError("Unknown field token(s): " + ", ".join("{" + name + "}" for name in unknown) + ". Pick tokens from the list.")


DOWNLOAD_RE = re.compile(r"(DFR|FPR)-[\w\-]+\.xlsx|DFR-Manager(?:-Beta)?-backup-[\w\-]+\.zip|Custody-[\w\-]+\.pdf|Print-[\w\-]+\.pdf|DFR-stats-[\w\-]+\.dfrstats|DFR-Items-[\w\-]+\.dfritems")  # NEW-116: .dfritems


def download_target(name: str) -> Path:
    """Only exports and backups made by the desk can be downloaded (never the live database)."""
    clean = Path(name or "").name
    if not DOWNLOAD_RE.fullmatch(clean):
        raise NotFound("That download is not available.")
    return DATA / clean


def image_mime(data: bytes):
    """The image type of an uploaded logo, or None when the bytes are not a usable image."""
    data = data or b""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 33 and data[12:16] == b"IHDR":
        return "image/png"
    if data.startswith(b"\xff\xd8\xff") and len(data) >= 32:
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 26:
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM" and len(data) >= 26:
        return "image/bmp"
    return None


def logo_mime():
    try:
        return image_mime(LOGO_PATH.read_bytes()) if LOGO_PATH.is_file() else None
    except OSError:
        return None


def id_list(values) -> list[int]:
    """Evidence ids from a request; a friendly error instead of Python's int() message."""
    ids = []
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        if not text.isdigit():
            raise ValueError(f"Evidence ids must be numbers (got {text[:20]}).")
        ids.append(int(text))
    return ids


def export_path(prefix: str, suffix: str) -> Path:
    """A new file name per export, even for two exports in the same second."""
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    target = DATA / f"{prefix}-{stamp}{suffix}"
    count = 2
    while target.exists():
        target = DATA / f"{prefix}-{stamp}-{count}{suffix}"
        count += 1
    return target


def acquisition_summary(acq: dict) -> str:
    """Text for the report's IMAGE ACQUISITION LOG field."""
    if not acq:
        return ""
    lines = []
    tool = " ".join(part for part in (acq.get("software") or "", acq.get("software_version") or "") if part)
    if tool:
        lines.append(f"Tool: {tool}")
    if acq.get("acquire_date"):
        lines.append(f"Date: {mdy(acq['acquire_date'])}")
    if acq.get("extraction_type"):
        lines.append(f"Type: {acq['extraction_type']}")
    if acq.get("volume"):
        lines.append(f"Size: {acq['volume']} {acq.get('scale') or 'GB'}")
    return "\n".join(lines)


LOG_SOURCES = {"original": "original_path", "working": "working_path"}  # NEW-139
LOG_READ_LIMIT = 8 * 1024 * 1024  # NEW-139: bytes read from a linked log (clean_log_text then keeps 200,000 characters)


class LogLinkBroken(Exception):
    """NEW-139: one or more extractions' linked imaging logs cannot be read when the report is written."""

    def __init__(self, broken: list):
        names = "; ".join(f"{row['label']}: {row['path']}" for row in broken)
        super().__init__(f"The link to the imaging log is broken ({names}). Reconnect it, use the short summary, or cancel.")
        self.broken = broken


def log_link_path(acq) -> str:
    """NEW-139: where an extraction's imaging log is: the Original or Working copy extraction path it was read from,
    plus the log's file name. '' when no log is linked (or the chosen path is empty)."""
    acq = dict(acq or {})
    name = Path(str(acq.get("log_file") or "").replace("\\", "/")).name
    column = LOG_SOURCES.get(acq.get("log_source") or "")
    folder = str(acq.get(column) or "").strip() if column else ""
    if not name or not column:
        return ""
    if not folder:
        return name  # the folder was cleared: broken (no folder)
    return str(Path(folder) / name)


def read_linked_log(acq) -> tuple[str, str]:
    """NEW-139 (1.0.32): the linked imaging log read fresh from its folder at Write report: (text, problem). The text is
    the whole log as in the file (hashes too), cleaned only of the byte-order mark, CR and control characters; nothing
    is stored. problem is a plain reason when the folder or file is missing, unreadable or empty (drive not mounted)."""
    acq = dict(acq or {})
    path = log_link_path(acq)
    if not path:
        return "", ""
    column = LOG_SOURCES.get(acq.get("log_source") or "")
    if not str(acq.get(column) or "").strip():
        return "", "The extraction path the log was linked to is empty."
    target = Path(path)
    try:
        if not target.parent.is_dir():
            return "", "The folder is not there (moved, renamed, or a drive or network share that is not connected)."
        if not target.is_file():
            return "", "The log file is not in that folder (moved, renamed or deleted)."
        with open(target, "rb") as handle:
            raw = handle.read(LOG_READ_LIMIT)
    except OSError as exc:
        return "", f"The log could not be read ({exc.strerror or exc.__class__.__name__})."
    text = clean_log_text(decode_text(raw))
    if not text.strip():
        return "", "The log file is empty."
    return text, ""


def acquisition_log(acq, linked: dict | None = None) -> str:
    """NEW-139 (1.0.32): what an extraction puts in the report's IMAGE ACQUISITION LOG: its linked imaging log, read
    fresh (linked: {acq id: text} read by report_file), else the short Tool / Date / Type / Size summary (no log
    linked: typed extractions, phones, extractions saved before 1.0.32; or the examiner chose the summary)."""
    if not acq:
        return ""
    text = (linked or {}).get(dict(acq).get("id")) or ""
    return text if text.strip() else acquisition_summary(acq)


def linked_logs(every: list, summary_ids) -> dict:
    """NEW-139: {acq id: log text} for the extractions with a linked log; LogLinkBroken lists the ones that cannot be
    read, unless the examiner chose the summary for them (summary_ids) for this report."""
    skip = {int(value) for value in (summary_ids or []) if str(value).isdigit()}
    texts, broken = {}, []
    for acq in every:
        acq = dict(acq)
        if acq["id"] in skip or not log_link_path(acq):
            continue
        text, problem = read_linked_log(acq)
        if problem:
            tool = " ".join(part for part in (acq.get("software") or "", acq.get("software_version") or "") if part) or "Extraction"
            broken.append({"id": acq["id"], "label": f"{tool}{', ' + mdy(acq['acquire_date']) if acq.get('acquire_date') else ''}",
                           "path": log_link_path(acq), "file": Path(str(acq.get("log_file") or "")).name, "source": acq.get("log_source") or "",
                           "folder": acq.get(LOG_SOURCES.get(acq.get("log_source") or "", "")) or "", "reason": problem})
        else:
            texts[acq["id"]] = text
    if broken:
        raise LogLinkBroken(broken)
    return texts


def find_log(folder: str, name: str, sha256: str = "") -> dict:
    """NEW-139: is the log just read (its file name, and the SHA-256 of what was read) in this folder?"""
    folder = clean_location(folder)
    name = Path(str(name or "").replace("\\", "/")).name
    if not folder or not name:
        return {"found": False, "reason": "Choose the folder that holds the log."}
    target = Path(folder) / name
    try:
        if not Path(folder).is_dir():
            return {"found": False, "folder": folder, "reason": f"{folder} is not there or is not a folder."}
        if not target.is_file():
            return {"found": False, "folder": folder, "reason": f"{name} is not in {folder}."}
        if sha256:
            digest = hashlib.sha256()
            with open(target, "rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(block)
            if digest.hexdigest() != str(sha256).lower():
                return {"found": False, "folder": folder, "reason": f"{name} in {folder} is a different file from the log that was read."}
    except OSError as exc:
        return {"found": False, "folder": folder, "reason": f"{target} could not be read ({exc.strerror or exc.__class__.__name__})."}
    return {"found": True, "folder": folder, "file": name, "path": str(target)}


def relink_log(conn, acq_id: int, payload: dict) -> dict:
    """NEW-139: reconnect an extraction's imaging log: a log file (its folder becomes the Original / Working copy path
    the log is linked to, its name the log file) or a folder holding the same file name. Checked before saving."""
    acq = conn.execute("SELECT * FROM acquisitions WHERE id = ?", (acq_id,)).fetchone()
    if not acq:
        raise NotFound("Extraction not found.")
    source = payload.get("source") or acq["log_source"] or "original"
    if source not in LOG_SOURCES:
        raise ValueError("Choose the Original or the Working copy extraction path.")
    chosen = clean_location(payload.get("path"))
    if not chosen:
        raise ValueError("Choose the log file or the folder that holds it.")
    path = Path(chosen)
    if path.is_dir():
        folder, name = chosen, Path(str(payload.get("file") or acq["log_file"] or "").replace("\\", "/")).name
    else:
        folder, name = str(path.parent), path.name
    found = find_log(folder, name)
    if not found["found"]:
        raise ValueError(found["reason"] + " The link was not changed.")
    conn.execute(f"UPDATE acquisitions SET {LOG_SOURCES[source]} = ?, log_file = ?, log_source = ? WHERE id = ?", (found["folder"], name, source, acq_id))
    return dict(conn.execute("SELECT * FROM acquisitions WHERE id = ?", (acq_id,)).fetchone())


def clean_log_link(payload: dict) -> tuple[str, str]:
    """NEW-139: the log file name (no folder part) and its source ('original' / 'working', '' for none) sent by the page."""
    name = Path(str(payload.get("log_file") or "").replace("\\", "/")).name.strip()
    source = str(payload.get("log_source") or "").strip()
    if source and source not in LOG_SOURCES:
        raise ValueError("The log source must be the Original or the Working copy extraction path.")
    return (name, source) if name and source else ("", "")


def mdy(value: str) -> str:
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", value or "")
    return f"{int(match.group(2))}/{int(match.group(3))}/{match.group(1)}" if match else (value or "")


def friendly_error(exc: Exception) -> tuple[int, str]:
    """Status code and a message a user can act on (no raw SQLite/Python text)."""
    if isinstance(exc, NotFound):
        return 404, str(exc) or "That item was not found."
    if isinstance(exc, MissingPackage):
        return 503, str(exc)
    if isinstance(exc, OutsideCase):
        return 403, str(exc)
    if isinstance(exc, sqlite3.IntegrityError):
        text = str(exc)
        if "cases.case_number" in text:
            return 409, "That case number already exists."
        if "evidence.evidence_number" in text or "evidence.year, evidence.seq" in text:
            return 409, "That DFR number is already in use."
        if "FOREIGN KEY" in text:
            return 400, "One of the selected items no longer exists. Reload the page and try again."
        if "NOT NULL" in text:
            return 400, "A required value is missing."
        return 409, "That change conflicts with an existing record."
    if isinstance(exc, sqlite3.OperationalError) and re.search(r"no such (column|table)", str(exc)):
        # NEW-35: never show raw SQLite text. Reconnecting runs the start-up check, which repairs the structure.
        traceback.print_exc()
        close_db()
        return 500, ("Part of the case database was missing, so this screen could not load. The desk has checked and repaired the database; "
                     "reload the page. If this keeps happening, use Settings > Backup > Undo last restore, or restore a DFR Manager backup.")
    if isinstance(exc, (TypeError, KeyError, IndexError, AttributeError)):
        traceback.print_exc()
        return 400, "That item was not found or the request was incomplete. Reload the page and try again."
    if isinstance(exc, PermissionError):
        return 400, f"Permission denied: {exc.filename or exc}"
    return 400, str(exc) or exc.__class__.__name__


def safe_rollback(conn) -> None:
    """Undo any partial writes from a request that failed."""
    try:
        conn.rollback()
    except sqlite3.Error:
        pass


def close_db():
    global _db
    with _db_lock:
        if _db is not None:
            _db.close()
            _db = None


def connect() -> sqlite3.Connection:
    global _db
    with _db_lock:
        if _db is None:
            if STARTUP_ERROR:
                raise RuntimeError(STARTUP_ERROR)
            DATA.mkdir(parents=True, exist_ok=True)
            # NEW-30: ordered migrations; a pending one gets an automatic, verified backup first and is rolled back
            # (or the backup restored) on failure. A database from a newer version is refused untouched.
            recover_foreign_database()  # NEW-35: a non-DFR database (e.g. an old DFR Bench backup) is set aside first
            upgrade.migrate(DB_PATH, DESK_MIGRATIONS, APP_VERSION, DATA / "backups", protected=PROTECTED_TABLES)
            _db = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
            _db.row_factory = sqlite3.Row
            _db.execute("PRAGMA journal_mode=WAL")
            _db.execute("PRAGMA foreign_keys=ON")
            repaired = repair_schema(_db)  # NEW-35: a missing column is added, never a raw 'no such column' page
            if repaired:
                print("Repaired the database structure (added: " + ", ".join(repaired[:10]) + ")")
            try:
                named = normalize_extraction_software(_db)  # NEW-103
                if named:
                    print(f"Named the extraction software of {named} extraction(s) (TX1 / FTK Imager / X-Ways / Digital Collector).")
            except Exception:
                pass  # never blocks the start
            try:
                adopted = adopt_case_folders(_db)
                if adopted:
                    print(f"Matched {adopted} case folder(s) to the folders their files are already in.")
            except Exception:
                pass  # never blocks the start; a missing folder is shown on the case and made on the next upload
        return _db


# NEW-30: the schema is versioned. Each step checks before it changes anything, so databases that were already
# upgraded the old ad-hoc way (no schema_version table) pass through unchanged and only get the version recorded.
# One-time jobs (the CVIP backfill, seeding the Settings lists) are migrations, so they run once, not on every start.
PROTECTED_TABLES = ("settings", "cases", "evidence", "drives", "acquisitions", "custody", "files", "audits", "audit_items", "tasks", "legal_docs",
                    "officer_contacts", "case_templates", "legal_sets", "passcodes", "item_imports", "custody_audit", "case_status_audit")


class _rows:
    """Run a migration step with sqlite3.Row results, whatever the caller's connection uses."""
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.saved = self.conn.row_factory
        self.conn.row_factory = sqlite3.Row
        return self.conn

    def __exit__(self, *exc):
        self.conn.row_factory = self.saved


def _m1_baseline(conn):
    for statement in SCHEMA.split(";"):
        statement = statement.strip()
        if statement and not statement.upper().startswith("PRAGMA"):
            conn.execute(statement)


def _m2_evidence_columns(conn):
    for column, definition in (("agency_number", "TEXT DEFAULT ''"), ("card_scale", "TEXT DEFAULT 'GB'"), ("warrant_served", "TEXT"), ("data_returned", "TEXT")):
        upgrade.add_column(conn, "evidence", column, definition)


def _m3_case_icac(conn):
    upgrade.add_column(conn, "cases", "icac", "TEXT DEFAULT 'No'")


def _m4_suspect_name(conn):  # NEW-21
    upgrade.add_column(conn, "cases", "suspect_name", "TEXT DEFAULT ''")


def _m5_acquisition_columns(conn):
    # hashes / segments: added by an earlier fix and since removed from the form, import and reports.
    # The columns stay so existing databases and backups keep working; nothing reads or writes them now.
    for column in ("extraction_type", "extraction_serial", "hashes", "segments"):
        upgrade.add_column(conn, "acquisitions", column, "TEXT DEFAULT ''")


def _m6_custody_agencies(conn):  # chain-of-custody agencies (older records have none and show the name alone)
    for column in ("from_agency", "to_agency"):
        upgrade.add_column(conn, "custody", column, "TEXT DEFAULT ''")


def _m7_tasks(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS tasks (
      id INTEGER PRIMARY KEY,
      case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
      title TEXT NOT NULL,
      done INTEGER DEFAULT 0,
      created TEXT NOT NULL,
      updated TEXT NOT NULL
    )""")


def _m8_cvip(conn):
    # NEW-29: CVIP Submission task. auto_key marks a task the desk keeps in step with the case (one per case at most);
    # submission_id is the ID typed after the task is completed. Both are added in place, existing rows keep their data.
    upgrade.add_column(conn, "tasks", "auto_key", "TEXT DEFAULT ''")
    upgrade.add_column(conn, "tasks", "submission_id", "TEXT DEFAULT ''")
    with _rows(conn):
        for case in conn.execute("SELECT id FROM cases WHERE icac = 'Yes'").fetchall():  # one-time backfill of existing ICAC cases
            sync_cvip_task(conn, case["id"], "Yes")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS tasks_auto_once ON tasks(case_id, auto_key) WHERE auto_key != ''")


def _m9_lists(conn):
    with _rows(conn):
        seed_named(conn, "titles", DEFAULT_TITLES, "2026-10-11b")
        seed_named(conn, "agencies", DEFAULT_AGENCIES, "2026-10-11b")


def _m10_desk_id(conn):
    """NEW-30: a stable random id for this desk, used by 'Export stats file' so the Supervisor Hub can tell desks apart."""
    if not conn.execute("SELECT 1 FROM settings WHERE key = 'desk_id'").fetchone():
        conn.execute("INSERT INTO settings(key, value) VALUES('desk_id', ?)", ("desk-" + secrets.token_hex(8),))


def _m11_new36(conn):
    """NEW-36: closed date and vault-relative folder per case, Mobile device condition, Legal Docs records, and
    'Loose Drive' items become Storage Devices with device type 'Loose Hard Drive'. Every step checks first."""
    upgrade.add_column(conn, "cases", "closed_on", "TEXT")
    upgrade.add_column(conn, "cases", "folder", "TEXT DEFAULT ''")
    upgrade.add_column(conn, "evidence", "device_condition", "TEXT DEFAULT ''")
    upgrade.add_column(conn, "evidence", "device_type", "TEXT DEFAULT ''")  # the very first release had no device type
    conn.execute("""CREATE TABLE IF NOT EXISTS legal_docs (
      id INTEGER PRIMARY KEY,
      case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
      record_type TEXT NOT NULL,
      record_name TEXT DEFAULT '',
      filename TEXT DEFAULT '',
      path TEXT DEFAULT '',
      size INTEGER DEFAULT 0,
      created TEXT NOT NULL,
      updated TEXT NOT NULL
    )""")
    conn.execute("UPDATE evidence SET evidence_type = 'Storage Device', device_type = 'Loose Hard Drive' WHERE evidence_type = 'Loose Drive'")
    conn.execute("UPDATE cases SET closed_on = substr(updated, 1, 10) WHERE status = 'Closed' AND (closed_on IS NULL OR closed_on = '')")
    with _rows(conn):
        for case in conn.execute("SELECT id, case_number FROM cases WHERE folder IS NULL OR folder = ''").fetchall():
            conn.execute("UPDATE cases SET folder = ? WHERE id = ?", (safe_name(case["case_number"]), case["id"]))


def _m12_new37(conn):
    """NEW-37: SW Data has no separate 'Account owner' any more; the item's Owner is the account owner. An account owner
    is copied into an empty Owner; when both are set and differ, Owner is kept and 'Account owner: X' is added to the
    item notes. The account_owner column and its values stay (nothing is dropped). Idempotent."""
    upgrade.add_column(conn, "evidence", "account_owner", "TEXT DEFAULT ''")
    upgrade.add_column(conn, "evidence", "notes", "TEXT DEFAULT ''")
    conn.execute("""UPDATE evidence SET owner = trim(account_owner)
                    WHERE trim(COALESCE(account_owner, '')) != '' AND trim(COALESCE(owner, '')) = ''""")
    with _rows(conn):
        rows = conn.execute("""SELECT id, owner, account_owner, notes FROM evidence
                               WHERE trim(COALESCE(account_owner, '')) != '' AND trim(COALESCE(owner, '')) != ''
                                 AND lower(trim(account_owner)) != lower(trim(owner))""").fetchall()
        for row in rows:
            line = f"Account owner: {row['account_owner'].strip()}"
            notes = row["notes"] or ""
            if line not in notes:
                conn.execute("UPDATE evidence SET notes = ? WHERE id = ?", ((notes.rstrip() + "\n" if notes.strip() else "") + line, row["id"]))
    # NEW-37: Legal Docs records get a user-entered Date (record_date). The system 'created' timestamp stays as it is;
    # existing records are left undated ('') - they are never back-filled from 'created'.
    upgrade.add_column(conn, "legal_docs", "record_date", "TEXT DEFAULT ''")


def _contact_key(name, agency, email, phone) -> tuple:
    """NEW-39: two contacts are the same when name, agency, email and phone match (trimmed, case-insensitive)."""
    return tuple((value or "").strip().lower() for value in (name, agency, email, phone))


def _m13_new39(conn):
    """NEW-39: request officer contacts (name, title, agency, email, phone). Seeded once from the officer details already
    on the cases, deduplicated on identical name + agency + email + phone (the title comes from the newest such case),
    and each case is linked to its contact. Cases keep their own copy of the officer details. Idempotent: a contact that
    already exists is never added twice and a case that is already linked is left alone."""
    conn.execute("""CREATE TABLE IF NOT EXISTS officer_contacts (
      id INTEGER PRIMARY KEY,
      name TEXT NOT NULL,
      title TEXT DEFAULT '',
      agency TEXT DEFAULT '',
      email TEXT DEFAULT '',
      phone TEXT DEFAULT '',
      created TEXT NOT NULL,
      updated TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS officer_contacts_name ON officer_contacts(name COLLATE NOCASE)")
    upgrade.add_column(conn, "cases", "officer_contact_id", "INTEGER")
    with _rows(conn):
        known = {_contact_key(r["name"], r["agency"], r["email"], r["phone"]): r["id"]
                 for r in conn.execute("SELECT * FROM officer_contacts ORDER BY id")}
        # A very old database may lack some of these columns (they are added later by repair_schema); read '' for those.
        have = {row[1] for row in conn.execute("PRAGMA table_info(cases)")}
        pick = lambda col: col if col in have else f"'' AS {col}"
        if "request_officer_name" not in have:
            return
        cases = conn.execute(f"""SELECT id, request_officer_name, {pick("request_officer_title")}, {pick("request_agency")}, {pick("email")},
                                        {pick("phone")}, officer_contact_id
                                 FROM cases WHERE trim(COALESCE(request_officer_name, '')) != ''
                                 ORDER BY COALESCE({pick("request_date").split(" AS ")[0]}, '') DESC, id DESC""").fetchall()
        stamp = now()
        for case in cases:
            key = _contact_key(case["request_officer_name"], case["request_agency"], case["email"], case["phone"])
            if key not in known:
                cur = conn.execute("INSERT INTO officer_contacts(name, title, agency, email, phone, created, updated) VALUES(?,?,?,?,?,?,?)",
                                   (case["request_officer_name"].strip(), (case["request_officer_title"] or "").strip(), (case["request_agency"] or "").strip(),
                                    (case["email"] or "").strip(), (case["phone"] or "").strip(), stamp, stamp))
                known[key] = cur.lastrowid
            if case["officer_contact_id"] is None:
                conn.execute("UPDATE cases SET officer_contact_id = ? WHERE id = ?", (known[key], case["id"]))


def _officer_names(raw) -> list:
    """NEW-40: the names in an old Settings 'officers' list (plain strings; a {title: ...} row is read too)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else []
        except json.JSONDecodeError:
            return []
    names = []
    for item in raw if isinstance(raw, list) else []:
        text = item.get("title") or item.get("name") if isinstance(item, dict) else item
        text = str(text or "").strip()[:300]
        if text and text.casefold() not in {name.casefold() for name in names}:
            names.append(text)
    return names


def fold_officers_into_contacts(conn, raw) -> int:
    """NEW-40: each name from an old officers list that is not already a contact (any contact with that name, trimmed,
    case-insensitive) becomes a name-only contact. Returns how many were added. Running it again adds nothing."""
    added = 0
    for name in _officer_names(raw):
        if conn.execute("SELECT 1 FROM officer_contacts WHERE trim(name) = ? COLLATE NOCASE", (name,)).fetchone():
            continue
        stamp = now()
        conn.execute("INSERT INTO officer_contacts(name, title, agency, email, phone, created, updated) VALUES(?, '', '', '', '', ?, ?)", (name, stamp, stamp))
        added += 1
    return added


def _m15_new50(conn):
    """NEW-50 (1.0.8): the case status 'On hold' is retired. Every case still on hold (any spelling in
    RETIRED_CASE_STATUSES, any case or spacing) becomes Open, the regular open status; nothing else changes (closed date,
    folder, tasks, evidence and the updated stamp are kept). Runs after the automatic verified backup and is idempotent: a
    second run finds nothing to change."""
    for row in conn.execute("SELECT id, status FROM cases").fetchall():
        status = row[1]
        if status is not None and " ".join(str(status).split()).casefold() in RETIRED_CASE_STATUSES:
            conn.execute("UPDATE cases SET status = 'Open' WHERE id = ?", (row[0],))


def _m14_new40(conn):
    """NEW-40: the Settings 'Officers' list is retired (Contacts replaces it). Its names that are not already contacts are
    copied into officer_contacts as name-only contacts. The old 'officers' setting row is left as it was and is no longer
    read or written, so nothing is lost and a rolled-back older program still finds its list. Idempotent."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'officers'").fetchone()
    if row and row[0]:
        fold_officers_into_contacts(conn, row[0])


def _m16_new67(conn):
    """NEW-67 (1.0.13): SW Data items get the Original and Working copy locations device items have on their extraction.
    Two evidence columns, blank for every existing item (nothing else changes). Idempotent: add_column skips a column
    that is already there."""
    for column in ("original_path", "working_path"):
        upgrade.add_column(conn, "evidence", column, "TEXT DEFAULT ''")


def _m17_new87(conn):
    """NEW-87 (1.0.17): a 'No extraction was possible' flag on the evidence item (the Write report checkbox can start
    from it). Existing items stay unticked. Idempotent: add_column skips a column that is already there."""
    upgrade.add_column(conn, "evidence", "no_extraction", "INTEGER DEFAULT 0")



def _m18_new90(conn):
    """NEW-90 (1.0.18): reusable case templates (presets for new cases) and a nullable case_template_id on cases
    so new items can inherit the template's checklist and legal defaults. Existing cases are unchanged (the new
    column is null). Search indexes are created here too (NEW-91). Idempotent."""
    conn.execute("""CREATE TABLE IF NOT EXISTS case_templates (
      id INTEGER PRIMARY KEY,
      name TEXT NOT NULL,
      request_agency TEXT DEFAULT '',
      request_city TEXT DEFAULT '',
      crime TEXT DEFAULT '',
      examiner_role TEXT DEFAULT 'Assisting',
      priority TEXT DEFAULT 'Normal',
      icac TEXT DEFAULT 'No',
      exam_notes TEXT DEFAULT '',
      request_officer_title TEXT DEFAULT '',
      legal TEXT DEFAULT '',
      checklist_platform TEXT DEFAULT '',
      checklist_json TEXT DEFAULT '[]',
      created TEXT NOT NULL,
      updated TEXT NOT NULL
    )""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS case_templates_name ON case_templates(name COLLATE NOCASE)")
    upgrade.add_column(conn, "cases", "case_template_id", "INTEGER")
    # Only index a column that is actually on the table. A DFR Bench file (or a half-repaired
    # database) may be mid-upgrade without every current column; migrate() must still finish.
    def _index_if_column(name, table, column):
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
            return
        cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column in cols:
            conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}({column})")
    _index_if_column("cases_case_number", "cases", "case_number")
    _index_if_column("cases_suspect_name", "cases", "suspect_name")
    _index_if_column("cases_examiner", "cases", "examiner")
    _index_if_column("evidence_evidence_number", "evidence", "evidence_number")
    _index_if_column("evidence_serial", "evidence", "serial")
    _index_if_column("evidence_imei", "evidence", "imei")
    _index_if_column("evidence_agency_number", "evidence", "agency_number")
    _index_if_column("legal_docs_record_name", "legal_docs", "record_name")


def _m19_new96(conn):
    """NEW-96 (1.0.20): each item remembers its folder name (evidence.folder). New items are named '<DFR number> <Make
    Model>'; existing items keep the folder they have now (named from the DFR number), so nothing is renamed on upgrade.
    Idempotent: only empty rows are filled."""
    upgrade.add_column(conn, "evidence", "folder", "TEXT DEFAULT ''")
    with _rows(conn):
        for row in conn.execute("SELECT id, evidence_number FROM evidence WHERE folder IS NULL OR folder = ''").fetchall():
            conn.execute("UPDATE evidence SET folder = ? WHERE id = ?", (safe_name(row["evidence_number"]), row["id"]))


def _m20_new97(conn):
    """NEW-97 (1.0.21): linked search warrant sets. A set ties at most one Search Warrant Affidavit, Search Warrant and
    Verified Inventory of one case together (legal_docs.set_id -> legal_sets.id); its files live in the set's own
    subfolder (legal_sets.folder) of the case's Search Warrants folder. Existing records stay standalone (set_id NULL),
    so no file moves on upgrade. Idempotent."""
    conn.execute("""CREATE TABLE IF NOT EXISTS legal_sets (
      id INTEGER PRIMARY KEY,
      case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
      folder TEXT DEFAULT '',
      created TEXT NOT NULL
    )""")
    upgrade.add_column(conn, "legal_docs", "set_id", "INTEGER DEFAULT NULL")
    upgrade.add_column(conn, "legal_docs", "folder", "TEXT DEFAULT ''")  # a standalone record's own folder, chosen once
    conn.execute("CREATE INDEX IF NOT EXISTS legal_docs_set ON legal_docs(set_id)")


def _m21_new105_109(conn):
    """NEW-105 (1.0.24): passcode history (passcodes table; entries tied to an owner and optionally a case / item).
    The passcodes already typed on items (evidence.password and the encryption passwords) are not copied: the list
    reads them from the items, so nothing is entered twice. NEW-109: acquisitions.media_model / media_serial, the drive
    or media named in a computer imaging log (never the device's own make / model / serial). Idempotent."""
    conn.execute("""CREATE TABLE IF NOT EXISTS passcodes (
      id INTEGER PRIMARY KEY,
      owner TEXT DEFAULT '',
      passcode TEXT DEFAULT '',
      kind TEXT DEFAULT 'PIN',
      source TEXT DEFAULT 'Owner provided',
      case_id INTEGER REFERENCES cases(id) ON DELETE SET NULL,
      evidence_id INTEGER REFERENCES evidence(id) ON DELETE SET NULL,
      device TEXT DEFAULT '',
      entry_date TEXT DEFAULT '',
      notes TEXT DEFAULT '',
      created TEXT NOT NULL,
      updated TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS passcodes_owner ON passcodes(owner)")
    for column in ("media_model", "media_serial"):
        upgrade.add_column(conn, "acquisitions", column, "TEXT DEFAULT ''")


def _m22_new110(conn):
    """NEW-110 (1.0.25): custody.txn_id groups the entries logged together (one intake / transfer / release / return of
    several items), so a transaction prints later with all of its items. Existing entries are grouped only when it is
    safe: same action, date, from / to name and agency, notes and the same logged-at second, on items of the same case,
    each item once. Every other entry stands alone (its own id). Nothing else is changed. Idempotent."""
    upgrade.add_column(conn, "custody", "txn_id", "TEXT DEFAULT ''")
    rows = conn.execute(
        "SELECT c.id, c.evidence_id, c.action, c.at, c.from_person, c.from_agency, c.to_person, c.to_agency, c.notes, c.created, e.case_id "
        "FROM custody c LEFT JOIN evidence e ON e.id = c.evidence_id WHERE COALESCE(c.txn_id, '') = '' ORDER BY c.id").fetchall()
    groups: dict = {}
    for row in rows:
        key = tuple("" if value is None else str(value) for value in (row[2], row[3], row[4], row[5], row[6], row[7], row[8], row[9], row[10]))
        groups.setdefault(key, []).append((row[0], row[1]))
    for key, members in groups.items():
        evidence_ids = [member[1] for member in members]
        if not key[7] or len(set(evidence_ids)) != len(evidence_ids):  # no logged-at time, or an item twice: not safe
            for member_id, _ in members:
                conn.execute("UPDATE custody SET txn_id = ? WHERE id = ?", (f"m{member_id}", member_id))
            continue
        txn = f"m{min(member[0] for member in members)}"
        conn.executemany("UPDATE custody SET txn_id = ? WHERE id = ?", [(txn, member_id) for member_id, _ in members])
    conn.execute("CREATE INDEX IF NOT EXISTS custody_txn ON custody(txn_id)")


def _m23_new116(conn):
    """NEW-116 (1.0.27): the log of item imports (Evidence > Export/Import). New table only. Idempotent."""
    conn.execute("""CREATE TABLE IF NOT EXISTS item_imports (
      id INTEGER PRIMARY KEY,
      at TEXT NOT NULL,
      file_name TEXT DEFAULT '',
      source TEXT DEFAULT '',
      source_version TEXT DEFAULT '',
      exported TEXT DEFAULT '',
      items_imported INTEGER DEFAULT 0,
      items_skipped INTEGER DEFAULT 0,
      custody_added INTEGER DEFAULT 0,
      cases_created INTEGER DEFAULT 0,
      details TEXT DEFAULT ''
    )""")


def _m24_new118(conn):
    """NEW-118 (1.0.28): an extraction's source media model / serial is the item's Hard drive model / serial (a computer's
    first drive; a storage device's own model / serial). Existing values are merged, nothing is lost: a blank item field
    is filled from the extraction (oldest extraction first); a matching value is kept once (on the item); a different
    value stays on the extraction (and is logged to media-sync.log); the item's own value is never overwritten. Phones /
    Other keep theirs on the extraction. No table changes. Idempotent."""
    saved_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        _merge_media(conn)
    finally:
        conn.row_factory = saved_factory


def _merge_media(conn, evidence_id: int | None = None):
    """NEW-118: merge the extractions' own source media values into the item's Hard drive fields (fill blanks only)."""
    rows = conn.execute(
        "SELECT a.id, a.media_model, a.media_serial FROM acquisitions a JOIN evidence e ON e.id = a.evidence_id "
        "WHERE e.evidence_type IN ('CPU', 'Storage Device', 'Loose Drive') AND (COALESCE(a.media_model, '') != '' OR COALESCE(a.media_serial, '') != '') "
        + ("AND a.evidence_id = ? " if evidence_id else "")
        + "ORDER BY a.evidence_id, COALESCE(NULLIF(substr(a.acquire_date, 1, 10), ''), '9999'), a.id", (evidence_id,) if evidence_id else ()).fetchall()
    for row in rows:
        values = {"media_model": row["media_model"] or "", "media_serial": row["media_serial"] or ""}
        conn.execute("UPDATE acquisitions SET media_model = '', media_serial = '' WHERE id = ?", (row["id"],))
        link_media(conn, row["id"], values)


def _m27_new139(conn):
    """NEW-139 (1.0.32): where an extraction's imaging log is (TX1, FTK Imager, X-Ways, Digital Collector): log_source
    says whether its folder is the extraction's Original or Working copy path (the existing columns hold the folder) and
    log_file is its file name. The log itself is never stored; Write report reads it from there. Existing extractions
    have no link and keep the short summary. Idempotent."""
    upgrade.add_column(conn, "acquisitions", "log_file", "TEXT DEFAULT ''")
    upgrade.add_column(conn, "acquisitions", "log_source", "TEXT DEFAULT ''")


def _m26_new134(conn):
    """NEW-134 (1.0.31): a 'No exam conducted' flag on the evidence item (the examiner extracted the data and passed it
    to another examiner for processing), stored like NEW-87's no_extraction. Existing items stay unticked. Idempotent."""
    upgrade.add_column(conn, "evidence", "no_exam", "INTEGER DEFAULT 0")


def _m25_new125(conn):
    """NEW-125 (1.0.29): the custody corrections log. Editing or removing a custody record keeps its original values,
    the reason and the time here (and in custody-audit.log). New table only. Idempotent."""
    conn.execute("""CREATE TABLE IF NOT EXISTS custody_audit (
      id INTEGER PRIMARY KEY,
      at TEXT NOT NULL,
      op TEXT NOT NULL,
      custody_id INTEGER,
      txn_id TEXT DEFAULT '',
      evidence_id INTEGER,
      case_id INTEGER,
      evidence_number TEXT DEFAULT '',
      reason TEXT DEFAULT '',
      before_json TEXT DEFAULT '{}',
      after_json TEXT DEFAULT '',
      app_version TEXT DEFAULT ''
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS custody_audit_evidence ON custody_audit(evidence_id)")


def _m28_new144(conn):
    """NEW-144 (1.0.34): the case close / reopen history (who, when, why). New table only; existing cases need no
    backfill (their earlier closes have no history). Idempotent."""
    conn.execute("""CREATE TABLE IF NOT EXISTS case_status_audit (
      id INTEGER PRIMARY KEY,
      at TEXT NOT NULL,
      op TEXT NOT NULL,
      case_id INTEGER,
      case_number TEXT DEFAULT '',
      reason TEXT DEFAULT '',
      closed_on TEXT DEFAULT '',
      examiner TEXT DEFAULT '',
      app_version TEXT DEFAULT ''
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS case_status_audit_case ON case_status_audit(case_id)")


DESK_MIGRATIONS = [
    (1, "baseline tables", _m1_baseline),
    (2, "evidence: agency number, card scale, warrant served, data returned", _m2_evidence_columns),
    (3, "cases: ICAC", _m3_case_icac),
    (4, "cases: suspect name", _m4_suspect_name),
    (5, "acquisitions: extraction type and serial (+ retired hashes/segments)", _m5_acquisition_columns),
    (6, "chain of custody: from/to agency", _m6_custody_agencies),
    (7, "case tasks", _m7_tasks),
    (8, "CVIP Submission task + Submission ID, one-time backfill", _m8_cvip),
    (9, "Settings lists: titles and agencies seeded once", _m9_lists),
    (10, "desk id for stats files", _m10_desk_id),
    (11, "NEW-36: case closed date and folder, device condition, Legal Docs, Loose Drive -> Storage Device", _m11_new36),
    (12, "NEW-37: SW account owner folded into Owner (column kept); Legal Docs record date", _m12_new37),
    (13, "NEW-39: request officer contacts, seeded from the cases (deduplicated)", _m13_new39),
    (14, "NEW-40: Settings officers list folded into the contacts (name only) and retired", _m14_new40),
    (15, "NEW-50: case status 'On hold' retired (those cases are Open)", _m15_new50),
    (16, "NEW-67: evidence original and working copy locations (SW Data)", _m16_new67),
    (17, "NEW-87: evidence no_extraction (No extraction was possible)", _m17_new87),
    (18, "NEW-90: case templates + case_template_id; NEW-91 search indexes", _m18_new90),
    (19, "NEW-96: evidence folder name (existing items keep theirs)", _m19_new96),
    (20, "NEW-97: linked search warrant sets (existing records stay standalone)", _m20_new97),
    (21, "NEW-105: passcode history; NEW-109: extraction source media model / serial", _m21_new105_109),
    (22, "NEW-110: custody transaction id (entries logged together; existing ones grouped only when safe)", _m22_new110),
    (23, "NEW-116: item import log", _m23_new116),
    (24, "NEW-118: extraction source media merged into the item's Hard drive model / serial (blanks filled, differences kept)", _m24_new118),
    (25, "NEW-125: custody corrections log (edited / removed custody records keep their original values and the reason)", _m25_new125),
    (26, "NEW-134: evidence no_exam (No exam conducted)", _m26_new134),
    (27, "NEW-139: extraction imaging log link (file name; Original or Working copy path)", _m27_new139),
    (28, "NEW-144: case close / reopen history (case_status_audit)", _m28_new144),
]
SCHEMA_VERSION = upgrade.latest_version(DESK_MIGRATIONS)


def ensure_columns(conn):
    """Bring an open connection to the current schema without recording versions (tests and old tools).
    Every step is idempotent, so running it twice is harmless. The desk itself uses upgrade.migrate()."""
    for _number, _name, step in DESK_MIGRATIONS:
        step(conn)
    conn.commit()


CVIP_TASK = "CVIP Submission"
CVIP_KEY = "cvip"


def sync_cvip_task(conn, case_id: int, icac: str) -> None:
    """NEW-29: an ICAC case has exactly one 'CVIP Submission' task. Switching ICAC to No removes it only while it is
    still open and has no Submission ID; a completed task or one with an ID is kept."""
    task = conn.execute("SELECT * FROM tasks WHERE case_id = ? AND auto_key = ? ORDER BY id LIMIT 1", (case_id, CVIP_KEY)).fetchone()
    if icac == "Yes":
        if task:
            return
        same = conn.execute("SELECT id FROM tasks WHERE case_id = ? AND lower(trim(title)) = lower(?) ORDER BY id LIMIT 1", (case_id, CVIP_TASK)).fetchone()
        if same:  # a CVIP task typed by hand earlier is adopted, not duplicated
            conn.execute("UPDATE tasks SET auto_key = ? WHERE id = ?", (CVIP_KEY, same["id"]))
        else:
            conn.execute("INSERT INTO tasks(case_id, title, done, created, updated, auto_key) VALUES(?,?,0,?,?,?)",
                         (case_id, CVIP_TASK, now(), now(), CVIP_KEY))
    elif task and not task["done"] and not (task["submission_id"] or "").strip():
        conn.execute("DELETE FROM tasks WHERE id = ?", (task["id"],))


def cvip_state(conn, case_id: int) -> str:
    """NEW-36 CVIP boxes: 'done' when the CVIP Submission task is completed (YES), 'open' while it is still to do
    (both boxes blank), 'none' when the case has no CVIP task, i.e. not an ICAC case (NO)."""
    task = conn.execute(
        "SELECT done FROM tasks WHERE case_id = ? AND (auto_key = ? OR lower(trim(title)) = lower(?)) ORDER BY done DESC, id LIMIT 1",
        (case_id, CVIP_KEY, CVIP_TASK),
    ).fetchone()
    if not task:
        return "none"
    return "done" if task["done"] else "open"


def first_intake_row(conn, evidence_id: int):
    """The item's first chain-of-custody Intake record (by the date the examiner entered, then created, then id)."""
    return conn.execute(
        "SELECT at, from_person, from_agency FROM custody WHERE evidence_id = ? AND lower(trim(action)) = 'intake' AND COALESCE(at, '') != '' ORDER BY at, created, id LIMIT 1",
        (evidence_id,),
    ).fetchone()


def first_intake(conn, evidence_id: int) -> str:
    """NEW-36: the item's first chain-of-custody 'Intake' action date (the date the examiner entered, not logged-at)."""
    row = first_intake_row(conn, evidence_id)
    return (row["at"] or "")[:10] if row else ""


def first_intake_officer(conn, evidence_id: int) -> str:
    """NEW-136: the From / releasing person on that same Intake record for this item."""
    row = first_intake_row(conn, evidence_id)
    return ((row["from_person"] or "").strip() if row else "")


CASE_AGENT_ROLES = {"investigator", "case agent"}


def case_agent_sw_data(case, evidence) -> bool:
    """NEW-45: the examiner is the case agent (role Investigator) and the item is SW Data: no separate intake happens,
    the data arrives from the provider, so the 'Data returned' date is the intake date."""
    role = (case["examiner_role"] if case is not None and "examiner_role" in case.keys() else "") or ""
    return role.strip().casefold() in CASE_AGENT_ROLES and (evidence["evidence_type"] or "") == "SW Data"


def effective_intake(conn, case, evidence) -> tuple[str, str]:
    """NEW-45: (intake date, where it came from: 'returned' | 'custody' | ''). For Case Agent SW Data the Data returned
    date wins even when an Intake custody entry exists (the custody record is kept as it is); without a returned date
    the Intake entry is used. Everything else (Assisting cases, other item types) keeps the first Intake entry."""
    if case_agent_sw_data(case, evidence):
        returned = (evidence["data_returned"] if "data_returned" in evidence.keys() else "") or ""
        if returned.strip():
            return returned.strip()[:10], "returned"
    intake = first_intake(conn, evidence["id"])
    return intake, "custody" if intake else ""


def setting(conn, key, default=""):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def json_list(conn, key, default):
    raw = setting(conn, key, "")
    if not raw:
        return list(default)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return list(default)
    return data if isinstance(data, list) else list(default)


def save_list(conn, key, values):
    clean = []
    for value in values or []:
        text = str(value or "").strip()
        if text and text.casefold() not in {item.casefold() for item in clean}:
            clean.append(text)
    clean.sort(key=str.casefold)
    set_setting(conn, key, json.dumps(clean))
    return clean


def named_rows(conn, key, defaults) -> list[dict]:
    raw = json_list(conn, key, defaults)
    rows = []
    seen = set()
    for item in raw:
        if isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            abbr = str(item.get("abbr") or "").strip()
            akas = [str(name).strip() for name in item.get("akas") or [] if str(name).strip()]
        else:
            title = str(item or "").strip()
            abbr = ""
            akas = []
        if title and title.casefold() not in seen:
            seen.add(title.casefold())
            rows.append({"title": title, "abbr": abbr, "akas": akas})
    rows.sort(key=lambda row: row["title"].casefold())
    return rows


def seed_named(conn, key, defaults, version: str) -> None:
    if setting(conn, key + "_seed") == version:
        return
    rows = named_rows(conn, key, defaults)
    by_title = {row["title"].casefold(): row for row in rows}
    aka_names = set()
    for item in defaults:
        title = item["title"] if isinstance(item, dict) else str(item)
        abbr = item.get("abbr", "") if isinstance(item, dict) else ""
        akas = item.get("akas", []) if isinstance(item, dict) else []
        aka_names.update(name.casefold() for name in akas)
        current = by_title.get(title.casefold())
        if not current:
            row = {"title": title, "abbr": abbr, "akas": list(akas)}
            rows.append(row)
            by_title[title.casefold()] = row
        else:
            if not current["abbr"] and abbr:
                current["abbr"] = abbr
            if not current.get("akas") and akas:
                current["akas"] = list(akas)
    for row in list(rows):
        owner = next((item for item in rows if row["title"].casefold() in {name.casefold() for name in item.get("akas") or []}), None)
        if owner and owner is not row:
            if not owner["abbr"] and row["abbr"]:
                owner["abbr"] = row["abbr"]
    rows = [row for row in rows if row["title"].casefold() not in aka_names]
    save_named(conn, key, rows)
    set_setting(conn, key + "_seed", version)


def save_named(conn, key, values) -> list[dict]:
    rows = []
    seen = set()
    for item in values or []:
        if isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            abbr = str(item.get("abbr") or "").strip()
            akas = []
            for name in item.get("akas") or []:
                text = str(name or "").strip()
                if text and text.casefold() not in {saved.casefold() for saved in akas} and text.casefold() != title.casefold():
                    akas.append(text)
        else:
            title = str(item or "").strip()
            abbr = ""
            akas = []
        if title and title.casefold() not in seen:
            seen.add(title.casefold())
            rows.append({"title": title, "abbr": abbr, "akas": akas})
    rows.sort(key=lambda row: row["title"].casefold())
    set_setting(conn, key, json.dumps(rows))
    return rows


def remember_named(conn, key, title: str, defaults) -> None:
    text = (title or "").strip()
    if not text:
        return
    rows = named_rows(conn, key, defaults)
    if text.casefold() not in {row["title"].casefold() for row in rows}:
        rows.append({"title": text, "abbr": ""})
        save_named(conn, key, rows)


def title_rows(conn) -> list[dict]:
    return named_rows(conn, "titles", DEFAULT_TITLES)


def agency_rows(conn) -> list[dict]:
    return named_rows(conn, "agencies", DEFAULT_AGENCIES)


def save_titles(conn, values) -> list[dict]:
    return save_named(conn, "titles", values)


def remember_title(conn, title: str) -> None:
    remember_named(conn, "titles", title, DEFAULT_TITLES)


def remember_agency(conn, title: str) -> None:
    remember_named(conn, "agencies", title, DEFAULT_AGENCIES)


def remember(conn, key, value, default):
    text = (value or "").strip()
    if not text:
        return
    values = json_list(conn, key, default)
    if text not in values:
        values.append(text)
        values.sort(key=str.casefold)
        save_list(conn, key, values)


# A state name followed by these words names a city or county, not a state agency
# ("Kansas City PD", "Washington County SO", "Virginia Beach PD"), so it is not split.
PLACE_WORDS = ("city", "county", "beach", "parish", "township", "town", "village", "borough", "d.c")


def split_agency(name: str) -> dict:
    """Sidebar rows for an agency: a leading US state name on row 1 and the rest on row 2.

    "South Dakota Division of Criminal Investigation" -> "South Dakota" / "Division of Criminal Investigation".
    The state must be a whole word at the start and be followed by more of the name.
    """
    text = re.sub(r"\s+", " ", (name or "").strip())
    for state in sorted(STATES, key=len, reverse=True):
        match = re.match(re.escape(state) + r"(?![\w'])[\s,\-–—:]*", text, re.IGNORECASE)
        if not match:
            continue
        rest = text[match.end():].strip()
        first = rest.split(" ", 1)[0].strip(".,").casefold()
        if not rest or first in PLACE_WORDS:
            break
        return {"state": text[:len(state)], "rest": rest, "full": text}
    return {"state": "", "rest": text, "full": text}


STATE_CODES = dict(zip(STATES, [
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME",
    "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA",
    "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
]))
ABBR_SKIP = {"of", "the", "and", "&", "for"}


# NEW-23: the Cases list shows only the request officer's last name (display only).
OFFICER_TITLES = {"sa", "s/a", "special", "agent", "sgt", "sergeant", "det", "detective", "officer", "ofc", "off", "deputy", "dep",
                  "trooper", "tpr", "lt", "lieutenant", "capt", "cpt", "captain", "cpl", "corporal", "inv", "investigator",
                  "chief", "sheriff", "inspector", "insp", "patrolman", "ptl", "mr", "mrs", "ms", "dr"}
NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "esq", "phd"}
NAME_PARTICLES = {"van", "von", "de", "del", "della", "der", "den", "la", "le", "da", "di", "du", "st", "dos", "das", "ter", "ten"}


def officer_last_name(name: str) -> str:
    """'First Last', 'Last, First', middle names/initials, suffixes and leading ranks -> the last name, as typed."""
    text = " ".join((name or "").split())
    if not text:
        return ""
    key = lambda token: token.strip(".,").casefold()
    parts = [part.strip() for part in text.split(",") if part.strip()]
    parts = [part for part in parts if not all(key(t) in NAME_SUFFIXES for t in part.split())] or parts
    comma_form = len(parts) >= 2
    tokens = parts[0].split() if comma_form else " ".join(parts).split()
    while len(tokens) > 1 and key(tokens[0]) in OFFICER_TITLES:
        tokens = tokens[1:]
    while len(tokens) > 1 and key(tokens[-1]) in NAME_SUFFIXES:
        tokens = tokens[:-1]
    if comma_form:
        return " ".join(tokens).strip(".")
    if len(tokens) == 1:
        return tokens[0] if key(tokens[0]) not in OFFICER_TITLES or len(text.split()) == 1 else text
    last = [tokens[-1]]
    for token in reversed(tokens[1:-1]):
        if key(token) not in NAME_PARTICLES:
            break
        last.insert(0, token)
    return " ".join(last)


def abbreviate_agency(name: str, rows: list[dict] | None = None) -> str:
    """Short agency name for the Cases and Dashboard lists (display only).

    A Settings > Agencies abbreviation wins. Otherwise a leading state name (the sidebar matcher)
    becomes its postal code and a space, and the rest become initials; ALL-CAPS words stay whole:
    "South Dakota Division of Criminal Investigation" -> "SD DCI", "Watertown PD" -> "WPD".
    """
    text = re.sub(r"\s+", " ", (name or "").strip())
    if not text:
        return ""
    folded = text.casefold()
    for row in rows or []:
        if row.get("abbr") and (row.get("title", "").casefold() == folded or any(aka.casefold() == folded for aka in row.get("akas") or [])):
            return row["abbr"]
    lines = split_agency(text)
    prefix = STATE_CODES.get(lines["state"].title() if lines["state"] else "", "")
    if lines["state"] and not prefix:
        prefix = next((code for state, code in STATE_CODES.items() if state.casefold() == lines["state"].casefold()), "")
    parts = []
    for word in lines["rest"].split(" "):
        if word.casefold() in ABBR_SKIP:
            continue
        clean = re.sub(r"['’]s$", "", word, flags=re.IGNORECASE)
        clean = re.sub(r"[^A-Za-z0-9]", "", clean)
        if not clean or clean.casefold() in ABBR_SKIP:
            continue
        parts.append(clean if len(clean) > 1 and clean.isupper() else clean[0].upper())
    initials = "".join(parts)
    if prefix:
        return f"{prefix} {initials}" if initials else prefix
    # A single plain word gives one letter, which helps nobody: show the name instead.
    return initials if len(initials) > 1 else text


def initials_of(value: str) -> str:
    return re.sub(r"[^A-Za-z]", "", value or "").upper()[:6]


def dfr_format(conn) -> dict:
    return {
        "prefix": setting(conn, "dfr_prefix", "DFR"),
        "year": setting(conn, "dfr_year", "Yes"),
        "hyphen": setting(conn, "dfr_hyphen", "Yes"),
        "digits": int(setting(conn, "dfr_digits", "3") or 3),
        "suffix": setting(conn, "dfr_suffix", "initials"),
        "suffix_text": setting(conn, "dfr_suffix_text", ""),
    }


def _suffix(conn, fmt: dict) -> str:
    choice = fmt.get("suffix") or "initials"
    if choice == "none":
        return ""
    if choice == "custom":
        return re.sub(r"[^A-Za-z0-9]", "", fmt.get("suffix_text") or "")[:8]
    return initials_of(setting(conn, "initials", ""))


def format_dfr(conn, year: int, seq: int, fmt: dict | None = None) -> str:
    fmt = fmt or dfr_format(conn)
    digits = max(2, min(5, int(fmt.get("digits") or 3)))
    parts = [fmt.get("prefix") or ""]
    if (fmt.get("year") or "Yes") == "Yes":
        parts.append(str(year))
    if (fmt.get("hyphen") or "Yes") == "Yes":
        parts.append("-")
    parts.append(f"{int(seq):0{digits}d}")
    parts.append(_suffix(conn, fmt))
    return "".join(parts)


def parse_dfr(conn, text: str, year: int, fmt: dict | None = None) -> int:
    fmt = fmt or dfr_format(conn)
    digits = max(2, min(5, int(fmt.get("digits") or 3)))
    prefix = re.escape(fmt.get("prefix") or "")
    year_part = str(year) if (fmt.get("year") or "Yes") == "Yes" else ""
    hyphen = r"-" if (fmt.get("hyphen") or "Yes") == "Yes" else ""
    suffix = re.escape(_suffix(conn, fmt))
    pattern = rf"^{prefix}{year_part}{hyphen}(\d{{{digits}}}){suffix}$"
    match = re.fullmatch(pattern, (text or "").strip())
    if not match:
        example = format_dfr(conn, year, 1, fmt)
        raise ValueError(f"DFR number must match the current format, like {example}.")
    return int(match.group(1))


def next_dfr(conn, year: int, initials: str = "") -> tuple[int, str]:
    fmt = dfr_format(conn)
    used = {row["seq"] for row in conn.execute("SELECT seq FROM evidence WHERE year = ?", (year,))}
    numbers = {row["evidence_number"] for row in conn.execute("SELECT evidence_number FROM evidence")}
    seq = 1
    # When the format leaves out the year, numbers from other years can collide.
    while seq in used or format_dfr(conn, year, seq, fmt) in numbers:
        seq += 1
    return seq, format_dfr(conn, year, seq, fmt)


# ---- NEW-36: case number template ([prefix][year2|year4][seq3..seq6][suffix] plus any separators) ----
CASE_TOKEN_RE = re.compile(r"\[(prefix|suffix|year2|year4|seq3|seq4|seq5|seq6)\]", re.I)


def check_case_template(template: str, prefix: str = "", suffix: str = "") -> str:
    template = (template or "").strip()
    if not template:
        raise ValueError("The case number template is empty.")
    if len(template) > 80 or len(prefix or "") > 20 or len(suffix or "") > 20:
        raise ValueError("The case number template, prefix or suffix is too long.")
    seqs = [token for token in CASE_TOKEN_RE.findall(template) if token.lower().startswith("seq")]
    if len(seqs) != 1:
        raise ValueError("The case number template needs exactly one case ID token ([seq3] to [seq6]).")
    leftover = CASE_TOKEN_RE.sub("", template)
    if re.search(r"[\[\]]", leftover):
        raise ValueError("Unknown token in the case number template. Use [prefix], [year2], [year4], [seq3]-[seq6] and [suffix].")
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', leftover + (prefix or "") + (suffix or "")):
        raise ValueError('Separators, prefix and suffix cannot use < > : " / \\ | ? * (the case number names its folder).')
    return template


def case_template(conn) -> tuple[str, str, str]:
    return (setting(conn, "case_template", DEFAULT_CASE_TEMPLATE) or DEFAULT_CASE_TEMPLATE,
            setting(conn, "case_prefix", ""), setting(conn, "case_suffix", DEFAULT_CASE_SUFFIX))


def format_case(template: str, prefix: str, suffix: str, year: int, seq: int) -> str:
    def token(match):
        name = match.group(1).lower()
        if name == "prefix":
            return prefix
        if name == "suffix":
            return suffix
        if name == "year2":
            return f"{year % 100:02d}"
        if name == "year4":
            return f"{year:04d}"
        return f"{seq:0{int(name[3])}d}"
    return CASE_TOKEN_RE.sub(token, template)


def case_pattern(template: str, prefix: str, suffix: str, year: int) -> re.Pattern:
    pattern, last = "", 0
    for match in CASE_TOKEN_RE.finditer(template):
        pattern += re.escape(template[last:match.start()])
        pattern += "(\\d+)" if match.group(1).lower().startswith("seq") else re.escape(format_case(match.group(0), prefix, suffix, year, 0))
        last = match.end()
    return re.compile("^" + pattern + re.escape(template[last:]) + "$", re.I)


def next_case_number(conn, year: int | None = None) -> str:
    """The next free case number for the year: one more than the highest number that already fits the template."""
    year = year or datetime.now().year
    template, prefix, suffix = case_template(conn)
    pattern = case_pattern(template, prefix, suffix, year)
    numbers = {row["case_number"].casefold() for row in conn.execute("SELECT case_number FROM cases")}
    seqs = [int(match.group(1)) for number in numbers if (match := pattern.match(number))]
    seq = max(seqs, default=0) + 1
    while format_case(template, prefix, suffix, year, seq).casefold() in numbers:
        seq += 1
    return format_case(template, prefix, suffix, year, seq)


WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_name(value: str, limit: int = 100) -> str:
    """Folder/file name that is valid on Windows and Linux and cannot climb out of its parent."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value or "").strip().rstrip(". ")
    if text in {"", ".", ".."}:
        return "item"
    if text.split(".")[0].strip().upper() in WINDOWS_RESERVED:
        text = "_" + text
    if len(text) > limit:
        stem, dot, ext = text.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            text = stem[: limit - len(ext) - 1].rstrip(". ") + "." + ext
        else:
            text = text[:limit].rstrip(". ")
    return text or "item"


def inside(parent: Path, child: Path) -> Path:
    if not child.resolve().is_relative_to(parent.resolve()):
        raise ValueError("That name would place files outside the vault.")
    return child


def vault_root(conn) -> Path:
    raw = setting(conn, "vault_path", "")
    path = Path(raw).expanduser() if raw else ROOT / "vault"
    path.mkdir(parents=True, exist_ok=True)
    return path


def clean_subfolder(text) -> str:
    """NEW-36: a vault subfolder typed by the examiner ('2026', 'Cases\\2026') as a safe relative path ('Cases/2026')."""
    # NEW-36: 100 per folder name, the limit the case folders made from a case number use (cutting a long case
    # number at 80 here pointed at a different folder from the one migration 11 and older versions made)
    parts = [safe_name(part) for part in re.split(r"[\\/]+", str(text or "").strip()) if part.strip() and part.strip() not in {".", ".."}]
    return "/".join(part for part in parts if part)


def case_relative(case) -> str:
    """NEW-36: the case folder relative to the vault, e.g. '2026/20260001NR'. Older rows without one use the case number."""
    folder = (case["folder"] if "folder" in case.keys() else "") or ""
    return clean_subfolder(folder) or safe_name(case["case_number"])


def case_path(conn, case) -> Path:
    """Where a case's folder lives (always inside the vault), without creating it."""
    root = vault_root(conn)
    return inside(root, root.joinpath(*case_relative(case).split("/")))


def case_folder(conn, case) -> Path:
    folder = case_path(conn, case)
    folder.mkdir(parents=True, exist_ok=True)  # a missing folder (moved or deleted outside the desk) is made again
    return folder


ITEM_FOLDER_LIMIT = 80  # NEW-96: '<DFR number> <Make Model>' is cut here (whole words where possible) to keep Windows paths short


def item_folder_name(evidence_number, make="", model="") -> str:
    """NEW-96: an item's folder name, '<DFR number> <Make Model>' (e.g. '26-0101-1 Apple iPhone 14'), valid on Windows:
    characters Windows refuses are dropped, runs of spaces become one, no trailing dots or spaces, at most
    ITEM_FOLDER_LIMIT characters. Without a make and model it is just the DFR number (the name older versions used)."""
    number = safe_name(str(evidence_number or "").strip(), ITEM_FOLDER_LIMIT)
    device = " ".join(" ".join(str(part or "") for part in (make, model)).split())
    device = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", device).strip().rstrip(". ")
    if not device or number == "item":
        return number
    room = ITEM_FOLDER_LIMIT - len(number) - 1
    if room < 3:
        return number
    if len(device) > room:
        cut = device[:room]
        device = (cut.rsplit(" ", 1)[0] if " " in cut[room // 2:] else cut).rstrip(". ")
    return safe_name(f"{number} {device}", ITEM_FOLDER_LIMIT) if device else number


def item_folder_of(evidence) -> str:
    """NEW-96: the folder name stored on the item; rows without one (older code paths) use the DFR number as before."""
    keys = evidence.keys() if hasattr(evidence, "keys") else ()
    stored = clean_subfolder(evidence["folder"]) if "folder" in keys and evidence["folder"] else ""
    return safe_name(stored) if stored else safe_name(evidence["evidence_number"])


def item_folder(conn, case, evidence) -> Path:
    folder = item_path(conn, case, evidence)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def item_path(conn, case, evidence) -> Path:
    """Where an item's folder lives, without creating it. evidence: the item row (or a DFR number, as older code passed)."""
    name = safe_name(evidence) if isinstance(evidence, str) else item_folder_of(evidence)
    return inside(case_path(conn, case), case_path(conn, case) / name)


class FolderRenameError(ValueError):
    pass


def _same_path(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _under(path_text: str, root_text: str) -> bool:
    root = root_text.rstrip("\\/")
    return path_text == root or path_text.startswith(root + "\\") or path_text.startswith(root + "/")


def remap_under(value, pairs):
    """NEW-96: a path string (or the strings inside a JSON value) under an old folder moved to the new one; others unchanged."""
    if isinstance(value, str):
        for a, b in pairs:
            if value and _under(value, a):
                return b.rstrip("\\/") + value[len(a.rstrip("\\/")):]
        return value
    if isinstance(value, list):
        return [remap_under(v, pairs) for v in value]
    if isinstance(value, dict):
        return {k: remap_under(v, pairs) for k, v in value.items()}
    return value


def folder_pairs(old: Path, new: Path) -> list:
    pairs = []
    for a, b in ((str(old), str(new)), (str(old.resolve()), str(new.resolve()))):
        if (a, b) not in pairs:
            pairs.append((a, b))
    return pairs


def rewrite_item_paths(conn, old: Path, new: Path, evidence_id: int) -> dict:
    """NEW-96: point every stored path inside the old item folder at the new one: file records (photos, reports, case
    files, extraction / AXIOM / Cellebrite reports added through Files), Legal Docs (vault-relative), and the
    Original / Working copy locations of every item and extraction. Runs inside the caller's transaction."""
    counts = {"files": 0, "legal_docs": 0, "locations": 0, "reports": 0}
    pairs = folder_pairs(old, new)
    for a, b in pairs:
        counts["files"] += repoint_files(conn, a, b)
    try:
        root = vault_root(conn).resolve()
        old_rel, new_rel = old.resolve().relative_to(root).as_posix(), new.resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        old_rel = new_rel = ""
    if old_rel:
        for row in conn.execute("SELECT id, path FROM files").fetchall():  # any vault-relative file record
            if row["path"] and not Path(row["path"]).is_absolute() and _under(row["path"].replace("\\", "/"), old_rel):
                conn.execute("UPDATE files SET path = ? WHERE id = ?", (new_rel + row["path"].replace("\\", "/")[len(old_rel):], row["id"]))
                counts["files"] += 1
        for row in conn.execute("SELECT id, path FROM legal_docs").fetchall():
            if row["path"] and _under(row["path"].replace("\\", "/"), old_rel):
                conn.execute("UPDATE legal_docs SET path = ? WHERE id = ?", (new_rel + row["path"].replace("\\", "/")[len(old_rel):], row["id"]))
                counts["legal_docs"] += 1
    for table in ("evidence", "acquisitions"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col in ("original_path", "working_path"):
            if col not in cols:
                continue
            for row in conn.execute(f"SELECT id, {col} AS p FROM {table} WHERE {col} != ''").fetchall():
                for a, b in pairs:
                    if _under(row["p"], a):
                        conn.execute(f"UPDATE {table} SET {col} = ? WHERE id = ?", (b + row["p"][len(a.rstrip(chr(92) + '/')):], row["id"]))
                        counts["locations"] += 1
                        break
    for row in conn.execute("SELECT id, exam_json FROM evidence WHERE exam_json LIKE '%path%'").fetchall():  # AXIOM / Cellebrite report paths
        try:
            exam = json.loads(row["exam_json"] or "{}")
        except ValueError:
            continue
        moved = remap_under(exam, pairs)
        if moved != exam:
            conn.execute("UPDATE evidence SET exam_json = ? WHERE id = ?", (json.dumps(moved), row["id"]))
            counts["reports"] += 1
    return counts


def log_folder_rename(entry: dict) -> None:
    """NEW-96: one line per folder rename (or refused rename) in folder-renames.log in the data folder."""
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "folder-renames.log", "a", encoding="utf-8") as log:
            log.write(json.dumps(dict({"at": now()}, **entry), ensure_ascii=False) + "\n")
    except OSError:
        pass


def rename_item_folder(conn, case, evidence_id: int, old_name: str, new_name: str) -> dict:
    """NEW-96: rename an item's folder on disk, then rewrite every stored path inside it, all in one transaction.
    If the target exists, or the rename fails (a file open in another program on Windows), nothing changes and a
    FolderRenameError says why. If the database update fails after the rename, the folder is renamed back."""
    parent = case_path(conn, case)
    old, new = inside(parent, parent / old_name), inside(parent, parent / new_name)
    entry = {"evidence_id": evidence_id, "from": str(old), "to": str(new)}
    if old_name == new_name:
        return {"renamed": False, "from": str(old), "to": str(new)}
    if new.exists() and not _same_path(old, new):
        log_folder_rename(dict(entry, result="refused: target exists"))
        raise FolderRenameError(f"The folder could not be renamed: '{new_name}' already exists in the case folder. "
                                f"The item keeps its folder '{old_name}' and its files stay where they are.")
    try:
        if _same_path(old, new):  # only the letter case changes (one folder on Windows): go through a temporary name
            temp = parent / f"{old_name}.renaming-{os.getpid()}"
            os.rename(old, temp)
            os.rename(temp, new)
        else:
            os.rename(old, new)
    except OSError as exc:
        log_folder_rename(dict(entry, result=f"refused: {exc.__class__.__name__}: {exc}"))
        raise FolderRenameError(f"The folder could not be renamed from '{old_name}' to '{new_name}' ({exc.strerror or exc}). "
                                "A file in it may be open in another program. Close it and try again. The item keeps its "
                                "old folder and its files stay where they are.") from exc
    try:
        conn.execute("SAVEPOINT item_folder_rename")
        counts = rewrite_item_paths(conn, old, new, evidence_id)
        conn.execute("UPDATE evidence SET folder = ? WHERE id = ?", (new_name, evidence_id))
        conn.execute("RELEASE SAVEPOINT item_folder_rename")
    except Exception as exc:
        conn.execute("ROLLBACK TO SAVEPOINT item_folder_rename")
        conn.execute("RELEASE SAVEPOINT item_folder_rename")
        try:
            os.rename(new, old)
        except OSError:
            pass
        log_folder_rename(dict(entry, result=f"rolled back: {exc}"))
        raise FolderRenameError(f"The folder could not be renamed ({exc}). The item keeps its folder '{old_name}'.") from exc
    log_folder_rename(dict(entry, result="renamed", **counts))
    return {"renamed": True, "from": str(old), "to": str(new), **counts}


def stored_path(conn, value: str) -> Path:
    """NEW-36: Legal Docs paths are stored relative to the vault (so Move vault needs no rewrite); older file rows are absolute."""
    path = Path(value or "")
    if not str(value or "").strip():
        return path
    return path if path.is_absolute() else vault_root(conn).joinpath(*re.split(r"[\\/]+", str(value)))


# NEW-103 (1.0.23): TX1 (Tableau TX1), FTK Imager and X-Ways Forensics are named extraction software choices. The
# stored names are the ones the log reader writes and report_engine._software_name recognises.
NAMED_EXTRACTION_SOFTWARE = ("TX1", "FTK Imager", "X-Ways", "Digital Collector")  # NEW-109 (1.0.24): + Digital Collector


def canonical_extraction_software(text: str) -> str:
    """'Tableau TX1', 'tx1', 'FTK', 'ftk imager 4.7', 'X-Ways Forensics', 'xways' -> TX1 / FTK Imager / X-Ways; anything
    else unchanged (GrayKey and Cellebrite names are left alone, as report_engine checks them first)."""
    name = (text or "").strip()
    low = name.lower()
    if re.search(r"digital\s*collector", low):  # NEW-109: 'Cellebrite Digital Collector' is the named Digital Collector
        return "Digital Collector"
    if not name or "graykey" in low or "gray key" in low or "cellebrite" in low or "ufed" in low:
        return name
    if re.search(r"\btx1\b", low) or "tableau" in low:
        return "TX1"
    if "ftk" in low:
        return "FTK Imager"
    if re.search(r"x-?ways", low):
        return "X-Ways"
    if re.search(r"digital\s*collector", low):  # NEW-109 ('Cellebrite Digital Collector' is caught by 'cellebrite' above)
        return "Digital Collector"
    return name


def normalize_extraction_software(conn) -> int:
    """NEW-103: extractions typed as 'Other' software that name TX1 / Tableau, FTK or X-Ways get the named choice. A
    version number typed after the name (e.g. 'FTK Imager 4.7.1') moves to the version box when that is empty.
    Idempotent (named rows are skipped); runs at every start, no schema change. Returns the number of rows changed."""
    changed = 0
    with _rows(conn):
        rows = conn.execute("SELECT id, software, software_version FROM acquisitions WHERE COALESCE(software, '') != ''").fetchall()
        for row in rows:
            current = row["software"] or ""
            named = canonical_extraction_software(current)
            if named == current or named not in NAMED_EXTRACTION_SOFTWARE:
                continue
            version = row["software_version"] or ""
            if not version:
                found = re.search(r"\b(?:v(?:er(?:sion)?)?\.?\s*)?(\d+(?:\.\d+)+(?:\s+SR-\d+)?)", current, re.I)
                version = found.group(1) if found else ""
            conn.execute("UPDATE acquisitions SET software = ?, software_version = ? WHERE id = ?", (named, version, row["id"]))
            changed += 1
    if changed:
        conn.commit()
    return changed


def adopt_case_folders(conn) -> int:
    """NEW-36: migration 11 names each existing case's folder from its case number (as the old code did). When that
    folder does not exist but every file of the case sits in one existing folder directly in the vault (made by an
    older version with a different name rule, e.g. a long case number cut at another length), use that folder.
    Idempotent: cases whose folder exists, or that sit in a subfolder, are left alone."""
    root = vault_root(conn).resolve()
    changed = 0
    for case in conn.execute("SELECT id, folder FROM cases").fetchall():
        folder = case["folder"] or ""
        if not folder or "/" in folder or (root / folder).is_dir():
            continue
        parents = set()
        for row in conn.execute("SELECT path FROM files WHERE case_id = ?", (case["id"],)).fetchall():
            try:
                rel = Path(row["path"]).resolve().relative_to(root)
            except (ValueError, OSError):
                continue
            if len(rel.parts) > 1:
                parents.add(rel.parts[0])
        if len(parents) == 1:
            found = parents.pop()
            if (root / found).is_dir() and found not in ("_Deleted", ".dfr-incoming"):
                taken = conn.execute("SELECT 1 FROM cases WHERE folder = ? AND id != ?", (found, case["id"])).fetchone()
                if not taken:
                    conn.execute("UPDATE cases SET folder = ? WHERE id = ?", (found, case["id"]))
                    changed += 1
    if changed:
        conn.commit()
    return changed


def vault_relative(conn, path: Path) -> str:
    return path.resolve().relative_to(vault_root(conn).resolve()).as_posix()


def archive_folder(conn, folder: Path) -> Path | None:
    """Move a deleted item's or case's folder into the vault's _Deleted folder (nothing is erased)."""
    if not folder.is_dir():
        return None
    root = vault_root(conn)
    dest_root = root / "_Deleted"
    dest_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    relative = folder.resolve().relative_to(root.resolve())
    dest = dest_root / (" - ".join(relative.parts) + f" ({stamp})")
    shutil.move(str(folder), str(dest))
    return dest


def move_folder(conn, old: Path, new: Path) -> None:
    """Move an item/case folder after a renumber or case change and repoint file records."""
    if old.resolve() == new.resolve() or not old.is_dir():
        return
    if new.exists() and any(new.iterdir()):
        raise ValueError(f"Cannot move files: {new} already exists.")
    new.parent.mkdir(parents=True, exist_ok=True)
    if new.exists():
        new.rmdir()
    shutil.move(str(old), str(new))
    repoint_files(conn, str(old), str(new))
    try:  # NEW-36: Legal Docs keep vault-relative paths
        root = vault_root(conn).resolve()
        old_rel, new_rel = old.resolve().relative_to(root).as_posix(), new.resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return
    for row in conn.execute("SELECT id, path FROM legal_docs").fetchall():
        if row["path"] == old_rel or row["path"].startswith(old_rel + "/"):
            conn.execute("UPDATE legal_docs SET path = ? WHERE id = ?", (new_rel + row["path"][len(old_rel):], row["id"]))


def repoint_files(conn, old_text: str, new_text: str) -> int:
    """Rewrite absolute file paths under old_text to new_text (folder moves and NEW-36: Move vault)."""
    changed = 0
    for row in conn.execute("SELECT id, path FROM files").fetchall():
        path = row["path"] or ""
        if path == old_text or path.startswith(old_text.rstrip("\\/") + os.sep) or path.startswith(old_text.rstrip("\\/") + "/"):
            conn.execute("UPDATE files SET path = ? WHERE id = ?", (new_text.rstrip("\\/") + path[len(old_text.rstrip("\\/")):], row["id"]))
            changed += 1
    return changed


def unique_target(folder: Path, filename: str) -> Path:
    target = folder / filename
    stem, suffix = Path(filename).stem, Path(filename).suffix
    count = 2
    while target.exists():
        target = folder / f"{stem} ({count}){suffix}"
        count += 1
    return target


LEGAL_STAT_TYPES = {"search_warrants": "Search Warrant", "subpoenas": "Subpoena"}  # NEW-37: exact types only
LEGAL_STAT_ROLES = ("Investigator", "Assisting")  # NEW-83: both roles; a case has one role, so it is never counted twice. Blank is still excluded


def legal_stats(conn, year: str = "", month: str = "", through_day: str = "") -> dict:
    """NEW-37 / NEW-83: Stats > Search Warrants / Subpoenas. Counts Legal Docs records of exactly type 'Search Warrant'
    (not Affidavit, Verified Inventory or Return) and 'Subpoena' on cases whose Role is Investigator or Assisting
    (NEW-83; a case has only one role, so the same case is never counted twice), dated by the record's user-entered
    Date. With a year and/or month filter, undated records are left out (and counted in 'undated' so the screen can
    say so); with no filter every record counts."""
    year = (year or "").strip(); month = (month or "").strip().zfill(2) if (month or "").strip() else ""
    out = {key: 0 for key in LEGAL_STAT_TYPES}
    out.update({"undated": {key: 0 for key in LEGAL_STAT_TYPES}, "roles_counted": list(LEGAL_STAT_ROLES)})
    marks = ",".join("?" * len(LEGAL_STAT_ROLES))
    rows = conn.execute(f"""SELECT l.id, l.case_id, c.case_number, l.record_type, l.record_name,
                                   COALESCE(l.record_date, '') AS record_date
                            FROM legal_docs l JOIN cases c ON c.id = l.case_id
                            WHERE l.record_type IN (?, ?) AND c.examiner_role IN ({marks})
                            ORDER BY COALESCE(l.record_date, ''), c.case_number, l.id""",
                        (*LEGAL_STAT_TYPES.values(), *LEGAL_STAT_ROLES)).fetchall()
    keys = {value: key for key, value in LEGAL_STAT_TYPES.items()}
    records = []
    for row in rows:
        key, stamp = keys[row["record_type"]], row["record_date"] or ""
        if not stamp:
            out["undated"][key] += 1
            if year or month:
                continue
        elif (year and stamp[:4] != year) or (month and stamp[5:7] != month):
            continue
        elif through_day and stamp[8:10] > str(through_day).zfill(2):  # NEW-106: month to date / same point last month
            continue
        out[key] += 1
        records.append({"id": row["id"], "case_id": row["case_id"], "case_number": row["case_number"] or "",
                        "record_type": row["record_type"] or "", "record_name": row["record_name"] or "",
                        "record_date": stamp})
    out["records"] = records
    return out


# ---------------- NEW-104: the folder a loose case file goes into ----------------
def case_subfolders(conn, case, depth: int = 4) -> list[str]:
    """NEW-104: the case folder's subfolders ('Documents', 'Documents/Search Warrants/SW 1', '26-0101-1 Apple iPhone',
    ...) as relative paths with '/', sorted, for the Add file folder picker. Documents is always offered (made on use)."""
    root = case_path(conn, case)
    found = {DOCS}
    if root.is_dir():
        def walk(folder: Path, rel: str, level: int):
            if level > depth:
                return
            try:
                children = sorted((p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.name.casefold())
            except OSError:
                return
            for child in children:
                sub = f"{rel}/{child.name}" if rel else child.name
                found.add(sub)
                walk(child, sub, level + 1)
        walk(root, "", 1)
    return sorted(found, key=lambda text: [part.casefold() for part in text.split("/")])


def upload_subfolder(conn, case, raw) -> Path:
    """NEW-104: where a loose file added on the Files tab is saved. raw is the picked folder relative to the case folder
    ('Documents', 'Documents\\Subpoenas', a new name...); '.' is the case folder itself. The page always sends the
    folder picked (Documents is preselected); a request without one (older scripts / tests) keeps the old place, the
    case folder. Names are made Windows-safe and the result always stays inside the case folder."""
    root = case_folder(conn, case)
    if raw is None:
        return root
    text = unquote(str(raw))
    if text.strip() in ("", ".", "/", "\\"):
        return root
    rel = clean_subfolder(text) or DOCS
    folder = inside(root, root.joinpath(*rel.split("/")))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ---------------- NEW-105: passcode history ----------------
PASSCODE_KINDS = ["PIN", "Pattern", "Password", "Alphanumeric", "Biometric note", "Other"]
PASSCODE_SOURCES = ["Owner provided", "Found in extraction", "Brute force / GrayKey", "Other"]
ITEM_PASSCODE_FIELDS = (("password", "Device passcode"), ("encrypt_password", "Encryption password"), ("decrypt_password", "Decryption password"))


def _guess_kind(text: str) -> str:
    value = (text or "").strip()
    if re.fullmatch(r"\d{4,8}", value):
        return "PIN"
    if re.fullmatch(r"[1-9](?:[-,\s]?[1-9]){3,8}", value) and not value.isdigit():
        return "Pattern"
    if re.search(r"[A-Za-z]", value) and re.search(r"\d", value):
        return "Alphanumeric"
    return "Password"


# NEW-113 (1.0.27): values typed where there is no passcode ('None', 'Unknown', 'N/A', ...) are not passcodes: the
# Passcodes page leaves them out (the stored values are kept as typed).
NOT_A_PASSCODE = {"none", "unknown", "unk", "n/a", "na", "n.a", "not applicable", "not known", "no passcode", "no password",
                  "no pin", "no code", "nil", "null", "-", "--", "---", "?", "??"}


def not_a_passcode(value) -> bool:
    text = re.sub(r"\s+", " ", str(value or "")).strip().strip(".").strip().lower()
    return not text or text in NOT_A_PASSCODE


def passcode_rows(conn) -> list[dict]:
    """NEW-105: every passcode the desk knows, newest first. Entries saved on the Passcodes page (origin 'entry') plus
    the passcodes typed on items (origin 'item': the Password box of Add / Edit evidence, a drive's password and the
    encryption passwords), read live from the items so nothing is typed twice. Each row says on how many other
    devices the same passcode is used (case-sensitive, trimmed)."""
    rows = []
    for row in conn.execute("""SELECT p.*, c.case_number, e.evidence_number, e.make, e.model, e.case_id AS item_case
                               FROM passcodes p LEFT JOIN evidence e ON e.id = p.evidence_id
                               LEFT JOIN cases c ON c.id = COALESCE(p.case_id, e.case_id) ORDER BY p.id DESC"""):
        rows.append({"id": row["id"], "origin": "entry", "owner": row["owner"] or "", "passcode": row["passcode"] or "",
                     "kind": row["kind"] or "", "source": row["source"] or "", "case_id": row["case_id"] or row["item_case"],
                     "case_number": row["case_number"] or "", "evidence_id": row["evidence_id"], "evidence_number": row["evidence_number"] or "",
                     "device": row["device"] or " ".join(part for part in (row["make"] or "", row["model"] or "") if part),
                     "date": row["entry_date"] or "", "notes": row["notes"] or ""})
    for item in conn.execute("""SELECT e.*, c.case_number FROM evidence e JOIN cases c ON c.id = e.case_id ORDER BY e.year DESC, e.seq DESC"""):
        keys = item.keys()
        found = [(field, label, item[field]) for field, label in ITEM_PASSCODE_FIELDS if field in keys and (item[field] or "").strip()]
        found += [("drive", "Drive password", d["password"]) for d in conn.execute(
            "SELECT password FROM drives WHERE evidence_id = ? AND COALESCE(password, '') != ''", (item["id"],))]
        for field, label, value in found:
            source = "Brute force / GrayKey" if field == "password" and (item["brute_force"] or "") == "Yes" else "Owner provided"
            rows.append({"id": f"item-{item['id']}-{field}", "origin": "item", "field": field, "owner": item["owner"] or "",
                         "passcode": value.strip(), "kind": _guess_kind(value), "source": source, "case_id": item["case_id"],
                         "case_number": item["case_number"] or "", "evidence_id": item["id"], "evidence_number": item["evidence_number"] or "",
                         "device": " ".join(part for part in (item["make"] or "", item["model"] or "") if part) or (item["evidence_type"] or ""),
                         "date": (item["created"] or "")[:10], "notes": label})
    rows = [row for row in rows if not not_a_passcode(row["passcode"])]  # NEW-113
    devices = {}
    for row in rows:
        devices.setdefault(row["passcode"], set()).add(row["evidence_id"] or f"entry-{row['id']}")
    for row in rows:
        row["reused"] = max(0, len(devices.get(row["passcode"], ())) - 1) if row["passcode"] else 0
    return rows


def save_passcode(conn, payload: dict, passcode_id: int | None = None) -> dict:
    owner = (payload.get("owner") or "").strip()
    text = str(payload.get("passcode") or "").strip()
    if not text:
        raise ValueError("Type the passcode or password.")
    if not_a_passcode(text):  # NEW-113: 'None' / 'Unknown' would never be listed
        raise ValueError(f"'{text}' is not a passcode. Only save a passcode or password that was used.")
    kind = payload.get("kind") or "PIN"
    source = payload.get("source") or "Owner provided"
    check_choice("Type", kind, PASSCODE_KINDS)
    check_choice("Source", source, PASSCODE_SOURCES)
    evidence_id = int(payload.get("evidence_id") or 0) or None
    case_id = int(payload.get("case_id") or 0) or None
    if evidence_id:
        item = conn.execute("SELECT case_id, owner FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
        if not item:
            raise NotFound("That evidence item was not found.")
        case_id = item["case_id"]
        owner = owner or (item["owner"] or "")
    elif case_id and not conn.execute("SELECT 1 FROM cases WHERE id = ?", (case_id,)).fetchone():
        raise NotFound("That case was not found.")
    if not owner:
        raise ValueError("Type the owner's name (the person the passcode belongs to).")
    values = (owner, text, kind, source, case_id, evidence_id, (payload.get("device") or "").strip(),
              parse_date(payload.get("date")) or "", (payload.get("notes") or "").strip(), now())
    if passcode_id:
        if not conn.execute("SELECT 1 FROM passcodes WHERE id = ?", (passcode_id,)).fetchone():
            raise NotFound("That passcode entry was not found.")
        conn.execute("""UPDATE passcodes SET owner=?, passcode=?, kind=?, source=?, case_id=?, evidence_id=?, device=?, entry_date=?, notes=?, updated=?
                        WHERE id=?""", (*values, passcode_id))
    else:
        cur = conn.execute("""INSERT INTO passcodes(owner, passcode, kind, source, case_id, evidence_id, device, entry_date, notes, updated, created)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (*values, now()))
        passcode_id = cur.lastrowid
    return next(row for row in passcode_rows(conn) if row["origin"] == "entry" and row["id"] == passcode_id)


def legal_dict(conn, row) -> dict:
    data = row_dict(row)
    if data:
        data["subfolder"] = LEGAL_TYPES.get(data.get("record_type") or "", "Legal")
        data["set_id"] = data.get("set_id") or None  # NEW-97
        if data["set_id"]:
            folder = conn.execute("SELECT folder FROM legal_sets WHERE id = ?", (data["set_id"],)).fetchone()
            data["set_folder"] = folder["folder"] if folder else ""
            data["subfolder"] = f"{SET_PARENT}/{data['set_folder']}" if data["set_folder"] else data["subfolder"]
        data["missing"] = bool(data.get("path")) and not stored_path(conn, data["path"]).is_file()
    return data


# ---------------- NEW-97: linked search warrant sets ----------------
SET_TYPES = ("Search Warrant Affidavit", "Search Warrant", "Verified Inventory")  # one of each per set
SET_PARENT = "Search Warrants"  # the set folders sit in the case's Search Warrants folder (where all three types go)


class LegalMoveError(ValueError):
    pass


def log_legal_set(entry: dict) -> None:
    """NEW-97: one JSON line per set change that moves files (or a refused / rolled back one) in legal-sets.log."""
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "legal-sets.log", "a", encoding="utf-8") as log:
            log.write(json.dumps(dict({"at": now()}, **entry), ensure_ascii=False) + "\n")
    except OSError:
        pass


DOCS = "Documents"  # NEW-97: case folder / Documents / Search Warrants | Subpoenas | <other type>
SW_FAMILY = SET_TYPES + ("Search Warrant Return",)


def legal_parent(conn, case, record_type: str) -> Path:
    """Documents/Search Warrants for the search warrant family, Documents/Subpoenas, else Documents/<type folder>."""
    sub = SET_PARENT if record_type in SW_FAMILY else LEGAL_TYPES.get(record_type, "Other")
    return inside(case_path(conn, case), case_path(conn, case) / DOCS / sub)


def record_folder_name(row) -> str:
    """A standalone record's own folder: its name (the user's), with the date when the name is just the type."""
    name = (row["record_name"] or "").strip() or row["record_type"]
    if name == row["record_type"] and row["record_date"]:
        name = f"{name} {row['record_date']}"
    return safe_name(name, 80)


def legal_dir(conn, case, row, set_row=None, free=()) -> Path:
    """NEW-97: where a legal record's file belongs.
    Search warrant family: Documents/Search Warrants/<set folder> when linked, else Documents/Search Warrants/<own folder>.
    Subpoena: Documents/Subpoenas (all subpoena files together). Other types: Documents/<type folder>/<own folder>."""
    keys = row.keys()
    parent = legal_parent(conn, case, row["record_type"])
    set_id = row["set_id"] if "set_id" in keys else None
    if set_id:
        set_row = set_row or conn.execute("SELECT * FROM legal_sets WHERE id = ?", (set_id,)).fetchone()
        if set_row and set_row["folder"]:
            return inside(parent, parent / safe_name(set_row["folder"]))
    if row["record_type"] == "Subpoena":
        return parent
    own = (row["folder"] if "folder" in keys else "") or ""
    if not own:
        base, own, n = record_folder_name(row), record_folder_name(row), 2
        taken = {r["folder"] for r in conn.execute("SELECT folder FROM legal_docs WHERE case_id = ? AND id != ? AND folder != ''", (case["id"], row["id"]))}
        taken |= {r["folder"] for r in conn.execute("SELECT folder FROM legal_sets WHERE case_id = ?", (case["id"],))}
        taken -= set(free)  # the folder of a set being dissolved: its last record may keep it as its own folder
        here = stored_path(conn, row["path"]).parent.resolve() if ("path" in keys and row["path"]) else None
        while own in taken or ((parent / own).exists() and (parent / own).resolve() != here):
            own = f"{base} ({n})"; n += 1
    return inside(parent, parent / safe_name(own))


def user_filename(row, original: str) -> str:
    """NEW-97: files are named by the record's name (the user's document name) with the upload's extension."""
    suffix = Path(original or "").suffix.lower()[:12]
    stem = safe_name((row["record_name"] or row["record_type"]).strip(), 140)
    return safe_name(stem + suffix, 150) if suffix else stem


def legal_set_folder_name(conn, case, members) -> str:
    """NEW-97: a set's folder, named by the user: the warrant's own name (else the affidavit's / inventory's) when it
    is more than the bare type; otherwise 'SW Set - <date>' from the warrant's date (else the others'), else
    'SW Set - <case number>'. Valid on Windows, ' (2)' when already used. Stored; renaming the record that names
    it (or Rename set) renames the folder after a confirm (legal_rename_plan / apply_legal_rename)."""
    by_type = {m["record_type"]: m for m in members}
    order = ("Search Warrant", "Search Warrant Affidavit", "Verified Inventory")
    label = ""
    for kind in order:
        name = ((by_type.get(kind) or {"record_name": ""})["record_name"] or "").strip()
        if name and name not in SW_FAMILY:
            label = name
            break
    if not label:
        date = next((by_type[k]["record_date"] for k in order if by_type.get(k) and by_type[k]["record_date"]), "")
        label = f"SW Set - {date or case['case_number']}"
    base = safe_name(label, 80)
    ids = [m["id"] for m in members]
    used = {r["folder"] for r in conn.execute("SELECT folder FROM legal_sets WHERE case_id = ?", (case["id"],))}
    used |= {r["folder"] for r in conn.execute(f"SELECT folder FROM legal_docs WHERE case_id = ? AND folder != '' AND id NOT IN ({','.join('?' * len(ids))})", (case["id"], *ids))}
    mine = {m["folder"] for m in members if ("folder" in m.keys() and m["folder"])}  # a member's own folder can become the set's
    parent = legal_parent(conn, case, "Search Warrant")
    name, n = base, 2
    while name in used or ((parent / name).exists() and name not in mine):
        name = f"{base} ({n})"; n += 1
    return name


def set_members(conn, set_id) -> list:
    return conn.execute("SELECT * FROM legal_docs WHERE set_id = ? ORDER BY id", (set_id,)).fetchall() if set_id else []


def _check_set_types(rows) -> None:
    kinds = [r["record_type"] for r in rows]
    for r in rows:
        if r["record_type"] not in SET_TYPES:
            raise ValueError(f"Only a Search Warrant Affidavit, a Search Warrant and a Verified Inventory can be linked ('{r['record_name']}' is a {r['record_type']}).")
    for kind in SET_TYPES:
        if kinds.count(kind) > 1:
            raise ValueError(f"A set can hold only one {kind}. Unlink the other one first.")


def apply_legal_moves(conn, case, changes: list, action: str, cleanup=()) -> dict:
    """NEW-97: change the set of some legal records and move their files to match, all or nothing (same safety as
    NEW-96). changes: [(legal id, new set_id or None)]. Every file is checked first (a file with the same name already
    in the destination refuses the change); files are moved with os.rename; if a move fails (a file open in another
    program) or the database update fails, the files already moved go back and nothing changes. Empty set folders
    (cleanup: legal_sets rows to drop when left with no member) are removed. Each change is logged."""
    plan = []
    leaving = {legal_id for legal_id, new_set in changes if not new_set}
    free = set()
    for set_id in cleanup:  # a set every member leaves: its folder is free for one of them (no '(2)' on dissolve)
        ids = {r["id"] for r in conn.execute("SELECT id FROM legal_docs WHERE set_id = ?", (set_id,))}
        folder = conn.execute("SELECT folder FROM legal_sets WHERE id = ?", (set_id,)).fetchone()
        if ids and ids <= leaving and folder and folder["folder"]:
            free.add(folder["folder"])
    for legal_id, new_set in changes:
        row = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (legal_id,)).fetchone()
        future = dict(row); future["set_id"] = new_set
        if not new_set:
            future["folder"] = ""  # back to its own folder (chosen now)
        dest_dir = legal_dir(conn, case, _RowView(future), free=free)
        src = stored_path(conn, row["path"]) if row["path"] else None
        if src and src.is_file() and src.parent.resolve() != dest_dir.resolve():
            dest = dest_dir / src.name
            if dest.exists():
                log_legal_set({"case": case["case_number"], "action": action, "result": f"refused: {dest} exists"})
                raise LegalMoveError(f"'{src.name}' already exists in {dest_dir.name}. Nothing was moved or changed; rename one of the files first.")
            plan.append((row, new_set, src, dest))
        else:
            plan.append((row, new_set, None, None))
    own_folders = {}
    for row, new_set, src, dest in plan:  # remember each standalone record's own folder name
        if not new_set and row["record_type"] != "Subpoena":
            future = dict(row); future["set_id"] = None; future["folder"] = ""
            own_folders[row["id"]] = (dest.parent.name if dest else legal_dir(conn, case, _RowView(future), free=free).name)
    moved = []
    try:
        for row, new_set, src, dest in plan:
            if src:
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.rename(src, dest)
                moved.append((src, dest))
    except OSError as exc:
        for src, dest in reversed(moved):
            try:
                os.rename(dest, src)
            except OSError:
                pass
        log_legal_set({"case": case["case_number"], "action": action, "result": f"refused: {exc.__class__.__name__}: {exc}"})
        raise LegalMoveError(f"The files could not be moved ({exc.strerror or exc}). A file may be open in another program. "
                             "Close it and try again. Nothing was changed.") from exc
    try:
        conn.execute("SAVEPOINT legal_set_move")
        for row, new_set, src, dest in plan:
            conn.execute("UPDATE legal_docs SET set_id = ?, path = ?, folder = ?, updated = ? WHERE id = ?",
                         (new_set, vault_relative(conn, dest) if dest else row["path"], own_folders.get(row["id"], ""), now(), row["id"]))
        for set_id in cleanup:
            if not conn.execute("SELECT 1 FROM legal_docs WHERE set_id = ?", (set_id,)).fetchone():
                conn.execute("DELETE FROM legal_sets WHERE id = ?", (set_id,))
        conn.execute("RELEASE SAVEPOINT legal_set_move")
    except Exception as exc:
        conn.execute("ROLLBACK TO SAVEPOINT legal_set_move")
        conn.execute("RELEASE SAVEPOINT legal_set_move")
        for src, dest in reversed(moved):
            try:
                os.rename(dest, src)
            except OSError:
                pass
        log_legal_set({"case": case["case_number"], "action": action, "result": f"rolled back: {exc}"})
        raise LegalMoveError(f"The set could not be changed ({exc}). Nothing was changed.") from exc
    for src, dest in moved:
        remove_if_empty(src.parent, legal_parent(conn, case, "Search Warrant").parent)
    log_legal_set({"case": case["case_number"], "action": action, "result": "done",
                   "moved": [[str(a), str(b)] for a, b in moved]})
    return {"moved": len(moved)}


# ---------------- NEW-97 (1.0.21): a rename follows on disk ----------------
def set_label(members) -> str:
    """The name a set's folder is derived from (before ' (2)'): the warrant's name, else the affidavit's / inventory's."""
    by_type = {m["record_type"]: m for m in members}
    for kind in ("Search Warrant", "Search Warrant Affidavit", "Verified Inventory"):
        name = ((by_type.get(kind) or {"record_name": ""})["record_name"] or "").strip()
        if name and name not in SW_FAMILY:
            return safe_name(name, 80)
    return ""


def _named_by(folder: str, base: str) -> bool:
    return bool(base) and (folder == base or re.fullmatch(re.escape(base) + r" \(\d+\)", folder or "") is not None)


def legal_rename_plan(conn, row, new_name: str, new_set_folder: str = None) -> dict:
    """NEW-97: what renaming a record (or its set) changes on disk. Returns {} when nothing moves, else
    {'file': (src, dest) or None, 'folder': (old dir, new dir) or None, 'set_id': id or None, 'what': text}.
    Files are named by the record name, so a record's file follows its name; a standalone record's own folder follows
    its name; a set folder follows the record that names it (the warrant, else affidavit / inventory) or an explicit
    new_set_folder (Rename set). Subpoenas are renamed inside Documents/Subpoenas with ' (2)' on a clash."""
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
    new_name = (new_name or "").strip() or row["record_name"]
    src = stored_path(conn, row["path"]) if row["path"] else None
    src = src if (src and src.is_file()) else None
    plan = {"file": None, "folder": None, "set_id": None, "folder_field": None}
    parent = legal_parent(conn, case, row["record_type"])
    # folder
    if row["set_id"]:
        set_row = conn.execute("SELECT * FROM legal_sets WHERE id = ?", (row["set_id"],)).fetchone()
        members = set_members(conn, row["set_id"])
        if new_set_folder is not None:
            target = safe_name(new_set_folder.strip(), 80)
        else:
            old_label = set_label(members)
            new_label = set_label([dict(m, record_name=new_name) if m["id"] == row["id"] else m for m in members])
            target = new_label if (old_label != new_label and new_label and _named_by(set_row["folder"], old_label)) else None
        if target and set_row and target != set_row["folder"]:
            plan["folder"] = (parent / set_row["folder"], parent / target)
            plan["set_id"] = row["set_id"]
    elif row["record_type"] != "Subpoena" and row["folder"]:
        old_base = record_folder_name(row)
        new_base = record_folder_name(dict(row, record_name=new_name))
        here = src.parent if src else parent / row["folder"]
        if new_base != old_base and _named_by(row["folder"], old_base) and here.name == row["folder"] and here.is_dir():
            plan["folder"] = (here, parent / new_base)
            plan["folder_field"] = new_base
    if new_set_folder is None and src:
        want = user_filename(dict(row, record_name=new_name), src.name)
        old_want = user_filename(row, src.name)
        if src.name != want and (src.name == old_want or src.stem.startswith(Path(old_want).stem)):
            base_dir = plan["folder"][1] if plan["folder"] else src.parent
            if row["record_type"] == "Subpoena" and (base_dir / want).exists():
                dest = unique_target(base_dir, want)  # all subpoenas share one folder: ' (2)'
            else:
                dest = base_dir / want
            plan["file"] = (src, dest)
    if not plan["file"] and not plan["folder"]:
        return {}
    # nothing on disk yet (a set or record without files): only the stored folder name changes, no confirm needed
    plan["disk"] = bool(plan["file"] or (plan["folder"] and plan["folder"][0].is_dir()))
    parts = []
    if plan["file"]:
        parts.append(f"The file will be renamed from {plan['file'][0].name} to {plan['file'][1].name}")
    if plan["folder"]:
        n = len(set_members(conn, plan["set_id"])) if plan["set_id"] else 1
        parts.append(f"the folder will be renamed from {plan['folder'][0].name} to {plan['folder'][1].name}" + (f" (all {n} documents of the set)" if plan["set_id"] else ""))
    text = " and ".join(parts)
    plan["what"] = text[:1].upper() + text[1:]
    plan["case"] = case
    return plan


def plan_dict(plan) -> dict:
    if not plan or not plan.get("disk"):
        return {"rename": False}
    return {"rename": True, "message": plan["what"] + " and the records updated.",
            "file_from": plan["file"][0].name if plan["file"] else "", "file_to": plan["file"][1].name if plan["file"] else "",
            "folder_from": plan["folder"][0].name if plan["folder"] else "", "folder_to": plan["folder"][1].name if plan["folder"] else ""}


def apply_legal_rename(conn, row, plan, action="rename") -> None:
    """NEW-97: carry out a rename plan with NEW-96 safety: refuse on a clash, os.rename the folder then the file, put
    everything back if a step fails (a file open in another program) or the database update fails, rewrite every
    stored path (all set members for a set folder) in one SAVEPOINT, and log the result to legal-sets.log."""
    case = plan["case"]
    folder, file_ = plan["folder"], plan["file"]
    entry = {"case": case["case_number"], "action": action, "record": row["id"]}
    if folder and folder[1].exists() and folder[1].resolve() != folder[0].resolve():
        log_legal_set(dict(entry, result=f"refused: {folder[1]} exists"))
        raise LegalMoveError(f"A folder named '{folder[1].name}' already exists. Nothing was renamed; the name was not saved.")
    done = []
    try:
        if folder and not folder[0].is_dir():
            pass  # no folder on disk yet: only the stored name changes
        elif folder:
            tmp = None
            if folder[1].exists():  # case-only change on Windows: go through a temporary name
                tmp = folder[0].with_name(folder[0].name + ".renaming")
                os.rename(folder[0], tmp); done.append((folder[0], tmp)); os.rename(tmp, folder[1]); done[-1] = (folder[0], folder[1])
            else:
                os.rename(folder[0], folder[1]); done.append((folder[0], folder[1]))
        if file_:
            src = folder[1] / file_[0].name if (folder and file_[0].parent.resolve() == folder[0].resolve()) else file_[0]
            dest = file_[1]
            if dest.exists() and dest.resolve() != src.resolve() and dest.name.lower() != src.name.lower():
                raise FileExistsError(17, "already exists", str(dest))
            os.rename(src, dest); done.append((src, dest))
    except OSError as exc:
        for a, b in reversed(done):
            try:
                os.rename(b, a)
            except OSError:
                pass
        log_legal_set(dict(entry, result=f"refused: {exc.__class__.__name__}: {exc}"))
        if isinstance(exc, FileExistsError):
            raise LegalMoveError(f"A file named '{Path(exc.filename or '').name}' already exists there. Nothing was renamed; the name was not saved.") from exc
        raise LegalMoveError(f"The file or folder could not be renamed ({exc.strerror or exc}). A file may be open in another program. "
                             "Close it and try again. Nothing was changed.") from exc
    try:
        conn.execute("SAVEPOINT legal_rename")
        rows = set_members(conn, plan["set_id"]) if plan["set_id"] else [conn.execute("SELECT * FROM legal_docs WHERE id = ?", (row["id"],)).fetchone()]
        for r in rows:
            if not r["path"]:
                continue
            p = stored_path(conn, r["path"])
            if file_ and r["id"] == row["id"]:
                p = file_[1]
            elif folder and p.parent.resolve() == folder[0].resolve():
                p = folder[1] / p.name
            conn.execute("UPDATE legal_docs SET path = ?, filename = ?, updated = ? WHERE id = ?", (vault_relative(conn, p), p.name, now(), r["id"]))
        if plan["set_id"] and folder:
            conn.execute("UPDATE legal_sets SET folder = ? WHERE id = ?", (folder[1].name, plan["set_id"]))
        if plan.get("folder_field"):
            conn.execute("UPDATE legal_docs SET folder = ? WHERE id = ?", (plan["folder_field"], row["id"]))
        conn.execute("RELEASE SAVEPOINT legal_rename")
    except Exception as exc:
        conn.execute("ROLLBACK TO SAVEPOINT legal_rename")
        conn.execute("RELEASE SAVEPOINT legal_rename")
        for a, b in reversed(done):
            try:
                os.rename(b, a)
            except OSError:
                pass
        log_legal_set(dict(entry, result=f"rolled back: {exc}"))
        raise LegalMoveError(f"The rename could not be saved ({exc}). Nothing was changed.") from exc
    log_legal_set(dict(entry, result="renamed", moved=[[str(a), str(b)] for a, b in done]))


class _RowView(dict):
    def keys(self):
        return super().keys()


def remove_if_empty(folder: Path, stop: Path) -> None:
    """NEW-97: remove a set / record folder left empty by a move or a delete (and its empty parents up to Documents)."""
    try:
        stop = stop.resolve()
        folder = folder.resolve()
        while folder != stop and stop in folder.parents and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            folder = folder.parent
    except OSError:
        pass


def link_legal(conn, a_id: int, b_id: int) -> dict:
    """NEW-97: put two records in one set: both standalone -> a new set; one in a set -> the other joins it.
    Records already in two different sets are refused (unlink one first)."""
    a = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (a_id,)).fetchone()
    b = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (b_id,)).fetchone()
    if not a or not b:
        raise NotFound("That legal record was not found.")
    if a["id"] == b["id"]:
        raise ValueError("Choose a different record to link.")
    if a["case_id"] != b["case_id"]:
        raise ValueError("Only records of the same case can be linked.")
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (a["case_id"],)).fetchone()
    if a["set_id"] and b["set_id"] and a["set_id"] != b["set_id"]:
        raise ValueError("Both records are already in different sets. Unlink one of them first.")
    set_id = a["set_id"] or b["set_id"]
    members = {r["id"]: r for r in set_members(conn, set_id)}
    members[a["id"]] = a; members[b["id"]] = b
    _check_set_types(list(members.values()))
    conn.execute("SAVEPOINT legal_link")
    try:
        if not set_id:
            folder = legal_set_folder_name(conn, case, list(members.values()))
            set_id = conn.execute("INSERT INTO legal_sets(case_id, folder, created) VALUES(?,?,?)", (case["id"], folder, now())).lastrowid
        apply_legal_moves(conn, case, [(r["id"], set_id) for r in members.values() if r["set_id"] != set_id], "link")
        conn.execute("RELEASE SAVEPOINT legal_link")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT legal_link")
        conn.execute("RELEASE SAVEPOINT legal_link")
        raise
    return {"set_id": set_id}


def unlink_legal(conn, legal_id: int, deleting=False) -> dict:
    """NEW-97: take a record out of its set (its file goes back to its type's folder). A set left with one member is
    dissolved (that record becomes standalone too) and the empty set folder is removed."""
    row = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (legal_id,)).fetchone()
    if not row:
        raise NotFound("That legal record was not found.")
    if not row["set_id"]:
        return {"set_id": None}
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
    others = [r for r in set_members(conn, row["set_id"]) if r["id"] != row["id"]]
    changes = [] if deleting else [(row["id"], None)]
    if len(others) <= 1:
        changes += [(r["id"], None) for r in others]
    # deleting: the caller deletes the record (and its file) next, then drop_empty_set() removes the set if it is empty
    apply_legal_moves(conn, case, changes, "delete member" if deleting else "unlink", cleanup=[] if deleting else [row["set_id"]])
    return {"set_id": row["set_id"]}


def drop_empty_set(conn, case, set_id) -> None:
    if set_id and not conn.execute("SELECT 1 FROM legal_docs WHERE set_id = ?", (set_id,)).fetchone():
        conn.execute("DELETE FROM legal_sets WHERE id = ?", (set_id,))


def record_file(conn, case_id, evidence_id, target: Path, kind: str) -> int:
    """Insert or refresh the files row for a path (no duplicate rows for one file)."""
    existing = conn.execute("SELECT id FROM files WHERE path = ?", (str(target),)).fetchone()
    if existing:
        conn.execute(
            "UPDATE files SET case_id = ?, evidence_id = ?, filename = ?, size = ?, kind = ?, uploaded = ? WHERE id = ?",
            (case_id, evidence_id, target.name, target.stat().st_size, kind, now(), existing["id"]),
        )
        return int(existing["id"])
    cur = conn.execute(
        "INSERT INTO files(case_id, evidence_id, filename, path, size, kind, uploaded) VALUES(?,?,?,?,?,?,?)",
        (case_id, evidence_id, target.name, str(target), target.stat().st_size, kind, now()),
    )
    return int(cur.lastrowid)


def item_photos(conn, evidence_id: int) -> list[dict]:
    """NEW-46: the pictures filed under one evidence item (uploaded as photos, or image files in its Photos folder)."""
    photos = []
    for row in conn.execute("SELECT id, filename, path, size, kind, uploaded FROM files WHERE evidence_id = ? ORDER BY id", (evidence_id,)):
        path = Path(row["path"] or "")
        if not thumbs.is_image(row["filename"]):
            continue
        if row["kind"] != "photo" and path.parent.name.casefold() != "photos":
            continue
        photos.append({"id": row["id"], "filename": row["filename"], "path": row["path"], "size": row["size"], "uploaded": row["uploaded"],
                       "missing": not path.is_file(), "inline": path.suffix.lower() in thumbs.BROWSER_IMAGES})
    return photos


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def same_item_photo(conn, evidence_id: int, spooled: Path) -> dict | None:
    """NEW-58: a photo of the item with exactly the same bytes as an upload (the Device photos step reuses it instead of
    saving a second copy: only photos not already in the item's folder are saved)."""
    size = Path(spooled).stat().st_size
    digest = None
    for photo in item_photos(conn, evidence_id):
        path = Path(photo["path"] or "")
        try:
            if photo["missing"] or path.stat().st_size != size:
                continue
            digest = digest or file_sha256(spooled)
            if file_sha256(path) == digest:
                return photo
        except OSError:
            continue
    return None


def case_pictures(conn, case_id: int) -> list:
    """The image files of a case (item photos included), oldest first."""
    rows = conn.execute("SELECT id, case_id, evidence_id, filename, path, size, kind FROM files WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()
    return [row for row in rows if thumbs.is_image(row["filename"])]


def preview_source(conn, case_id: int, upload: Path, exclude: set | None = None):
    """NEW-59: the picture of this case whose thumbnail an upload is (a thumbnail dragged within the page and dropped
    back as a file by the browser), or None. Only a small JPEG is compared, so ordinary photos cost nothing."""
    if not thumbs.looks_like_preview(upload):
        return None
    for row in case_pictures(conn, case_id):
        if exclude and row["id"] in exclude:
            continue
        if thumbs.is_preview_of(upload, stored_path(conn, row["path"]), thumb_dir()):
            return row
    return None


def keep_modified_time(target: Path, value) -> None:
    """NEW-59b: the saved copy keeps the picked file's modified time (the browser's File.lastModified, ms)."""
    try:
        stamp = int(str(value or "").strip()) / 1000.0
    except ValueError:
        return
    if not 315532800 <= stamp <= time.time() + 86400 * 2:  # 1980 ... now (a bad clock or header is ignored)
        return
    try:
        os.utime(target, (target.stat().st_atime, stamp))
    except OSError:
        pass


THUMB_COPY_NAME = re.compile(r"^thumb(?: \(\d+\))?\.jpe?g$", re.IGNORECASE)
CLEANUP_KEY = "cleanup_new59"
CLEANUP_FOLDER = ("DFR Manager cleanup", "1.0.12 thumbnail copies")


def find_thumb_copies(conn) -> list:
    """NEW-59: files made by the 1.0.11 bug: a file row named thumb.jpg / 'thumb (2).jpg' whose file is a small JPEG
    that is the thumbnail of another picture of the same case (checked against the picture, not just the name).
    A copy of a copy counts when the chain ends at a real picture. -> [(row, original_row)]"""
    found, flagged = [], {}
    rows = [row for row in conn.execute("SELECT * FROM files ORDER BY id") if THUMB_COPY_NAME.match(row["filename"] or "")]
    pending = [row for row in rows if row["case_id"] and thumbs.looks_like_preview(stored_path(conn, row["path"]))]
    candidates = {row["id"] for row in pending}
    progress = True
    while pending and progress:
        progress = False
        for row in list(pending):
            for other in case_pictures(conn, row["case_id"]):
                if other["id"] == row["id"] or (other["id"] in candidates and other["id"] not in flagged):
                    continue
                if thumbs.is_preview_of(stored_path(conn, row["path"]), stored_path(conn, other["path"]), thumb_dir()):
                    root = flagged.get(other["id"], other)
                    flagged[row["id"]] = root
                    found.append((row, root))
                    pending.remove(row)
                    progress = True
                    break
    return found


def cleanup_thumb_copies(conn) -> dict:
    """NEW-59: once, on the first start of 1.0.12. Each thumbnail copy is taken off its item / case (files row removed;
    a remembered Device photos box pointing at it now points at the original) and the file is MOVED, not deleted,
    to <vault>\\DFR Manager cleanup\\1.0.12 thumbnail copies\\<same sub-path>, with cleanup-log.json beside it.
    The page shows a one-time notice with an Open folder button."""
    found = find_thumb_copies(conn)
    vault = vault_root(conn) if found else Path()
    folder = vault.joinpath(*CLEANUP_FOLDER)
    moved = []
    for row, original in found:
        source = stored_path(conn, row["path"])
        relative = None
        for inner, outer in ((source, vault), (source.resolve(), vault.resolve())):
            try:
                relative = inner.relative_to(outer)
                break
            except (ValueError, OSError):
                continue
        if relative is None:
            relative = Path("outside the vault") / source.name
        target = unique_target(folder / relative.parent, relative.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        size, digest = source.stat().st_size, file_sha256(source)
        shutil.move(str(source), str(target))
        thumbs.forget(source, thumb_dir())
        conn.execute("DELETE FROM files WHERE id = ?", (row["id"],))
        if row["evidence_id"]:
            key = report_photos_key(row["evidence_id"])
            try:
                saved = json.loads(setting(conn, key, "") or "null")
            except json.JSONDecodeError:
                saved = None
            if isinstance(saved, list) and row["id"] in saved:
                set_setting(conn, key, json.dumps([original["id"] if value == row["id"] else value for value in saved]))
        moved.append({"file_id": row["id"], "case_id": row["case_id"], "evidence_id": row["evidence_id"], "filename": row["filename"],
                      "was": str(source), "now": str(target), "size": size, "sha256": digest,
                      "thumbnail_of": {"file_id": original["id"], "filename": original["filename"], "path": original["path"]}})
    summary = {"version": APP_VERSION, "at": now(), "moved": len(moved), "folder": str(folder) if moved else "", "acknowledged": not moved}
    if moved:
        log = folder / "cleanup-log.json"
        old = []
        if log.is_file():
            try:
                old = json.loads(log.read_text(encoding="utf-8")).get("moved", [])
            except (OSError, ValueError, AttributeError):
                old = []
        log.write_text(json.dumps({"why": "DFR Manager 1.0.11 could save a photo's thumbnail (thumb.jpg) as a new photo when a thumbnail was dragged in the page. "
                                          "1.0.12 took these copies off their items and moved them here; nothing was deleted. Each entry gives the original photo it was made from.",
                                   "moved": old + moved}, indent=2), encoding="utf-8")
    set_setting(conn, CLEANUP_KEY, json.dumps(summary))
    conn.commit()
    return summary


def run_startup_cleanup(conn) -> None:
    """NEW-59: the one-time cleanup, skipped once done (a failure is logged and tried again next start)."""
    if setting(conn, CLEANUP_KEY, ""):
        return
    try:
        summary = cleanup_thumb_copies(conn)
        if summary["moved"]:
            print(f"Moved {summary['moved']} thumbnail cop{'y' if summary['moved'] == 1 else 'ies'} made by 1.0.11 to {summary['folder']}")
    except Exception:
        conn.rollback()
        write_crash("photo cleanup")


def cleanup_notice(conn):
    try:
        summary = json.loads(setting(conn, CLEANUP_KEY, "") or "null")
    except json.JSONDecodeError:
        return None
    if not isinstance(summary, dict) or not summary.get("moved") or summary.get("acknowledged"):
        return None
    return {"moved": summary["moved"], "folder": summary.get("folder", "")}


REPORT_PHOTO_SLOTS = 4


def report_photos_key(evidence_id: int) -> str:
    return f"report_photos:{int(evidence_id)}"


def remembered_report_photos(conn, evidence_id: int) -> list:
    """NEW-58: the Device photos last used in a report of this item (four slots: a photo of the item, or None). Photos
    removed since, or no longer on disk, come back empty."""
    try:
        saved = json.loads(setting(conn, report_photos_key(evidence_id), "") or "[]")
    except json.JSONDecodeError:
        saved = []
    photos = {photo["id"]: photo for photo in item_photos(conn, evidence_id) if not photo["missing"]}
    slots = []
    for index in range(REPORT_PHOTO_SLOTS):
        value = saved[index] if isinstance(saved, list) and index < len(saved) else None
        slots.append(photos.get(value) if isinstance(value, int) else None)
    return slots


def report_photo_choice(conn, evidence, chosen, template: Path) -> tuple[dict, list | None]:
    """NEW-58: the Device photos sent with Write report (a list of up to four file ids of the item's photos, None for an
    empty box) -> {PY_PHOTOn: path} and the ids to remember. Nothing to place when the template has no photo boxes."""
    if chosen is None:
        return {}, None
    if not isinstance(chosen, list):
        raise ValueError("Device photos must be a list of up to four photos.")
    if len(chosen) > REPORT_PHOTO_SLOTS:
        raise ValueError("Choose up to four device photos.")
    if not report_photos.template_photo_slots(template):
        return {}, None
    paths, ids = {}, []
    for index, value in enumerate(chosen):
        if value in (None, "", 0, False):
            ids.append(None)
            continue
        try:
            file_id = int(value)
        except (TypeError, ValueError):
            raise ValueError("A device photo was not recognised. Close Write report and open it again.") from None
        row = conn.execute("SELECT * FROM files WHERE id = ? AND evidence_id = ?", (file_id, evidence["id"])).fetchone()
        if not row:
            raise ValueError("A chosen device photo is not one of this item's photos. Close Write report and open it again.")
        path = Path(row["path"] or "")
        if not thumbs.is_image(row["filename"]):
            raise ValueError(f"{row['filename']} is not a picture, so it can't be placed in the report.")
        if not path.is_file():
            raise ValueError(f"{row['filename']} is no longer in the item's folder (moved or deleted outside DFR Manager).")
        if path.suffix.lower() in report_photos.HEIC_EXTS and not report_photos.heic_supported():
            raise ValueError(report_photos.heic_message(row["filename"]))
        paths[report_photos.PHOTO_TAGS[index]] = str(path)
        ids.append(file_id)
    return paths, ids + [None] * (REPORT_PHOTO_SLOTS - len(ids))


def thumb_dir() -> Path:
    """NEW-46: thumbnail cache in the app data folder (%LOCALAPPDATA%\\DFR Manager\\thumbs), never the vault."""
    return DATA / "thumbs"


INVALID_FILE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def rename_file(conn, row, wanted: str) -> dict:
    """NEW-46: rename a case file in its own folder. The extension stays; a name in use is refused."""
    wanted = (wanted or "").strip()
    if not wanted:
        raise ValueError("Enter a file name.")
    if INVALID_FILE_CHARS.search(wanted):
        raise ValueError('A file name cannot contain \\ / : * ? " < > |.')
    source = Path(row["path"])
    if not source.is_file():
        raise NotFound(f"{row['filename']} is no longer in the case folder (moved or deleted outside DFR Manager).")
    if Path(wanted).suffix.lower() != source.suffix.lower():
        wanted += source.suffix
    name = safe_name(wanted, 150)
    if name != wanted.rstrip(". ") or name.startswith("_") and not wanted.startswith("_"):
        raise ValueError("That is not a valid Windows file name.")
    target = source.with_name(name)
    if target.exists() and os.path.normcase(str(target)) != os.path.normcase(str(source)):
        raise ValueError(f"{name} already exists in that folder.")
    if conn.execute("SELECT 1 FROM files WHERE path = ? AND id != ?", (str(target), row["id"])).fetchone():
        raise ValueError(f"{name} already exists in that folder.")
    if target.name != source.name:
        thumbs.forget(source, thumb_dir())  # the cached thumbnail is keyed on the old path
        try:
            source.rename(target)
        except OSError:  # on Windows a file open in another program (Word, a photo viewer) cannot be renamed
            raise ValueError(f"{row['filename']} could not be renamed. It may be open in another program: close it and try again.") from None
    conn.execute("UPDATE files SET filename = ?, path = ? WHERE id = ?", (target.name, str(target), row["id"]))
    updated = dict(conn.execute("SELECT * FROM files WHERE id = ?", (row["id"],)).fetchone())
    updated["missing"] = False
    return updated


def row_dict(row) -> dict:
    return dict(row) if row else {}



# NEW-91: LIKE metacharacters so a search for 50% or _1 is taken literally.
_LIKE_META = re.compile(r"([\\%_])")


def like_pattern(text: str) -> str:
    return "%" + _LIKE_META.sub(r"\\\1", (text or "").strip()) + "%"


def _has_text(value) -> bool:
    return bool(str(value or "").strip())


def case_template_dict(row) -> dict:
    data = row_dict(row)
    if not data:
        return {}
    try:
        data["checklist"] = json.loads(data.get("checklist_json") or "[]")
    except json.JSONDecodeError:
        data["checklist"] = []
    return data


def list_case_templates(conn) -> list:
    return [case_template_dict(row) for row in conn.execute("SELECT * FROM case_templates ORDER BY name COLLATE NOCASE, id")]


def save_case_template(conn, body: dict, template_id: int | None = None) -> dict:
    """NEW-90: a reusable case preset. Case-specific fields (suspect, case number, dates, officer name, phone, email,
    folder) are not stored. 'legal' is the default legal authority for new items on a case started from this template
    (Consent / SW / and the other Legal values); checklist answers are defaults for new items too."""
    name = (body.get("name") or "").strip()
    if not name:
        raise ValueError("Enter a name for this case template.")
    if len(name) > 100:
        raise ValueError("The template name is too long (100 characters at most).")
    clash = conn.execute(
        "SELECT id FROM case_templates WHERE name = ? COLLATE NOCASE AND id != ?",
        (name, template_id or 0),
    ).fetchone()
    if clash:
        raise ValueError(f"A case template named {name} already exists.")
    role = body.get("examiner_role") or "Assisting"
    check_choice("Examiner role", role, ROLES)
    priority = body.get("priority") or "Normal"
    check_choice("Priority", priority, PRIORITIES)
    icac = body.get("icac") or "No"
    check_choice("ICAC", icac, ["Yes", "No"])
    crime = body.get("crime") or ""
    if crime and crime not in CRIMES:
        raise ValueError("Crime must come from the DFR Tracker list.")
    legal = body.get("legal") or ""
    check_choice("Legal", legal, [""] + LEGAL)
    platform = body.get("checklist_platform") or ""
    if platform not in ("", "android", "apple"):
        raise ValueError("Pre-exam checklist platform must be Android, Apple, or none.")
    checks = body.get("checklist") if "checklist" in body else None
    if checks is None and template_id:
        raw = conn.execute("SELECT checklist_json FROM case_templates WHERE id = ?", (template_id,)).fetchone()
        checks = json.loads((raw["checklist_json"] if raw else "[]") or "[]")
    if not isinstance(checks, list):
        checks = []
    checks = [int(i) for i in checks if str(i).lstrip("-").isdigit() and int(i) >= 0]
    payload = {
        "name": name,
        "request_agency": (body.get("request_agency") or "").strip(),
        "request_city": (body.get("request_city") or "").strip(),
        "crime": crime,
        "examiner_role": role,
        "priority": priority,
        "icac": icac,
        "exam_notes": body.get("exam_notes") or "",
        "request_officer_title": (body.get("request_officer_title") or "").strip(),
        "legal": legal,
        "checklist_platform": platform,
        "checklist_json": json.dumps(checks),
        "updated": now(),
    }
    if template_id:
        row = conn.execute("SELECT id FROM case_templates WHERE id = ?", (template_id,)).fetchone()
        if not row:
            raise NotFound("That case template was not found.")
        assignments = ", ".join(f"{key} = :{key}" for key in payload)
        payload["id"] = template_id
        conn.execute(f"UPDATE case_templates SET {assignments} WHERE id = :id", payload)
    else:
        payload["created"] = now()
        columns = ", ".join(payload)
        marks = ", ".join(f":{key}" for key in payload)
        cur = conn.execute(f"INSERT INTO case_templates({columns}) VALUES({marks})", payload)
        template_id = int(cur.lastrowid)
    return case_template_dict(conn.execute("SELECT * FROM case_templates WHERE id = ?", (template_id,)).fetchone())


def delete_case_template(conn, template_id: int) -> None:
    row = conn.execute("SELECT id FROM case_templates WHERE id = ?", (template_id,)).fetchone()
    if not row:
        raise NotFound("That case template was not found.")
    conn.execute("UPDATE cases SET case_template_id = NULL WHERE case_template_id = ?", (template_id,))
    conn.execute("DELETE FROM case_templates WHERE id = ?", (template_id,))


def apply_case_template_defaults(conn, case_row, body: dict, payload: dict) -> None:
    """NEW-90: a new evidence item on a case started from a template inherits blank legal / checklist from it."""
    tid = case_row["case_template_id"] if case_row and "case_template_id" in case_row.keys() else None
    if not tid:
        return
    tmpl = conn.execute("SELECT * FROM case_templates WHERE id = ?", (tid,)).fetchone()
    if not tmpl:
        return
    if not payload.get("legal") and (tmpl["legal"] or ""):
        payload["legal"] = tmpl["legal"]
    if not (body.get("checklist_platform") or body.get("checklist")) and (tmpl["checklist_platform"] or ""):
        payload["checklist_platform"] = tmpl["checklist_platform"] or ""
        payload["checklist_json"] = tmpl["checklist_json"] or "[]"


def report_precheck(conn, item: dict, case: dict, kind: str, template: str, no_extraction: bool, no_exam: bool = False) -> list:
    """NEW-89: warnings (not blockers) for the Write report popup. kind is the report flow; template is the file name.
    NEW-134: with 'No exam conducted' ticked the Forensic exam info warning is left out (the extraction ones stay)."""
    warnings = []
    def add(code, message, jump, field=""):
        warnings.append({"code": code, "message": message, "severity": "warning", "jump": jump, "field": field})
    etype = item.get("evidence_type") or ""
    device = etype in {"Etech", "CPU", "Storage Device"}
    mobile = etype == "Etech" or (kind or "").startswith("mobile")
    warrant = (kind == "warrant") or etype == "SW Data"
    if device:
        if not _has_text(item.get("make")) and not _has_text(item.get("model")):
            add("model", "Make and model are blank.", "item", "make")
        elif not _has_text(item.get("model")):
            add("model", "Model is blank.", "item", "model")
        if not _has_text(item.get("serial")):
            add("serial", "Serial number is blank.", "item", "serial")
        if mobile and not _has_text(item.get("imei")):
            add("imei", "IMEI is blank.", "item", "imei")
    if not warrant and not no_extraction:
        acqs = item.get("acquisitions") or []
        if not acqs:
            add("extraction", "No extraction date, software or version is recorded, and No extraction was possible is not ticked.", "extraction", "acqDate")
        else:
            missing = []
            for acq in acqs:
                bits = []
                if not acq.get("acquire_date"):
                    bits.append("date")
                if not _has_text(acq.get("software")):
                    bits.append("software")
                if not _has_text(acq.get("software_version")):
                    bits.append("version")
                if bits:
                    missing.append(bits)
            if missing:
                add("extraction", "An extraction is missing " + ", ".join(sorted({b for bits in missing for b in bits})) + ".", "extraction", "acqDate")
        exam = item.get("exam") or {}
        if no_exam:
            pass
        elif not exam or not any(
            exam.get(key) for key in ("proc_axiom", "proc_examine", "proc_cellebrite", "proc_griffeye", "proc_xways", "other_name", "software")
        ) and not (isinstance(exam, dict) and any(v for k, v in exam.items() if k not in {"media_subtags_saved", "versions"} and v)):
            add("exam", "Forensic exam info has not been filled in.", "exam")
    if mobile and not no_extraction and not warrant:
        platform = item.get("checklist_platform") or ""
        checks = item.get("checklist") or []
        if not platform or not checks:
            add("checklist", "The pre-exam checklist has not been started.", "checklist")
    legal = conn.execute("SELECT 1 FROM legal_docs WHERE case_id = ? LIMIT 1", (case.get("id") or item.get("case_id"),)).fetchone() if (case.get("id") or item.get("case_id")) else None
    if not legal:
        add("legal", "This case has no legal document on file.", "legal")
    if not _has_text(case.get("suspect_name")):
        add("suspect", "The case has no suspect name.", "suspect", "suspectName")
    slots = 0
    if not warrant and kind != "warrant":
        # templates with PY_PHOTO1..4 (Mobile / Computer / Storage) expect device photos
        path = templates_folder(conn) / Path(template or "").name
        if path.is_file():
            slots = report_photos.template_photo_slots(path)
        if not slots and template:
            name = (template or "").casefold()
            if any(word in name for word in ("mobile", "computer", "storage")) and "return" not in name:
                slots = 4
        photos = [p for p in (item.get("photos") or []) if not p.get("missing")]
        if slots and not photos:
            add("photos", "This report template has device photo boxes, but the item has no photos.", "photos")
    return warnings


def desk_search(conn, raw: str, limit: int = 80) -> dict:
    """NEW-91: cases and items by DFR number, case/agency number, suspect, investigator, serial, IMEI, model, owner,
    or legal document name. Grouped by case. A short LIKE query over indexed columns; fine for thousands of rows."""
    q = (raw or "").strip()
    if not q:
        return {"q": q, "groups": []}
    pat = like_pattern(q)
    esc = "\\"
    case_ids = set()
    item_hits: dict[int, list] = {}
    legal_hits: dict[int, list] = {}
    case_hit = set()

    def add_cases(rows, why):
        for row in rows:
            cid = row["id"]
            case_ids.add(cid)
            case_hit.add(cid)

    add_cases(conn.execute(
        """SELECT id FROM cases WHERE case_number LIKE ? ESCAPE ? OR request_agency LIKE ? ESCAPE ?
            OR suspect_name LIKE ? ESCAPE ? OR examiner LIKE ? ESCAPE ?
            OR request_officer_name LIKE ? ESCAPE ?""",
        (pat, esc, pat, esc, pat, esc, pat, esc, pat, esc),
    ).fetchall(), "case")

    for row in conn.execute(
        """SELECT id, case_id, evidence_number, owner, make, model, serial, imei, agency_number
           FROM evidence WHERE evidence_number LIKE ? ESCAPE ? OR agency_number LIKE ? ESCAPE ?
            OR serial LIKE ? ESCAPE ? OR imei LIKE ? ESCAPE ? OR model LIKE ? ESCAPE ?
            OR make LIKE ? ESCAPE ? OR owner LIKE ? ESCAPE ?""",
        (pat, esc, pat, esc, pat, esc, pat, esc, pat, esc, pat, esc, pat, esc),
    ).fetchall():
        case_ids.add(row["case_id"])
        why = []
        needle = q.casefold()
        def hit(val, label):
            if val and needle in str(val).casefold():
                why.append(label)
        hit(row["evidence_number"], "DFR number")
        hit(row["agency_number"], "agency number")
        hit(row["serial"], "serial")
        hit(row["imei"], "IMEI")
        hit(row["model"], "model")
        hit(row["make"], "make")
        hit(row["owner"], "owner")
        item_hits.setdefault(row["case_id"], []).append({
            "id": row["id"], "evidence_number": row["evidence_number"] or "", "owner": row["owner"] or "",
            "model": " ".join(p for p in ((row["make"] or "").strip(), (row["model"] or "").strip()) if p),
            "why": ", ".join(why) or "item",
        })

    for row in conn.execute(
        """SELECT id, case_id, record_name, filename FROM legal_docs
           WHERE record_name LIKE ? ESCAPE ? OR filename LIKE ? ESCAPE ?""",
        (pat, esc, pat, esc),
    ).fetchall():
        case_ids.add(row["case_id"])
        legal_hits.setdefault(row["case_id"], []).append({
            "id": row["id"], "record_name": row["record_name"] or row["filename"] or "Legal document",
        })

    if not case_ids:
        return {"q": q, "groups": []}
    # keep a stable, recent-first order, cap the number of case groups
    rows = conn.execute(
        f"SELECT * FROM cases WHERE id IN ({','.join('?' for _ in case_ids)}) ORDER BY request_date DESC, id DESC",
        list(case_ids),
    ).fetchall()
    groups = []
    for row in rows[:limit]:
        data = case_dict(row)
        groups.append({
            "case_id": data["id"],
            "case_number": data.get("case_number") or "",
            "suspect_name": data.get("suspect_name") or "",
            "request_agency": data.get("request_agency") or "",
            "examiner": data.get("examiner") or "",
            "case_match": data["id"] in case_hit,
            "items": item_hits.get(data["id"], []),
            "legal": legal_hits.get(data["id"], []),
        })
    return {"q": q, "groups": groups}


def case_dict(row) -> dict:
    data = row_dict(row)
    if data:
        data["year"] = (data.get("request_date") or data.get("created") or "")[:4]
        relative = case_relative(row)
        data["folder"] = relative
        data["subfolder"] = relative.rpartition("/")[0]
    return data


def evidence_dict(conn, row) -> dict:
    data = row_dict(row)
    if not data:
        return {}
    data["drives"] = [dict(item) for item in conn.execute(
        "SELECT * FROM drives WHERE evidence_id = ? ORDER BY id", (data["id"],)
    )]
    data["acquisitions"] = [dict(item) for item in conn.execute(
        "SELECT * FROM acquisitions WHERE evidence_id = ? ORDER BY id", (data["id"],)
    )]
    media_view(conn, data, data["acquisitions"])  # NEW-118
    edited = custody_edit_counts(conn, data["id"])  # NEW-125
    data["custody"] = [dict(item, edited=edited.get(item["id"], 0)) for item in conn.execute(
        "SELECT * FROM custody WHERE evidence_id = ? ORDER BY COALESCE(at, ''), created, id", (data["id"],)
    )]
    try:
        data["checklist"] = json.loads(data.get("checklist_json") or "[]")
    except json.JSONDecodeError:
        data["checklist"] = []
    try:
        data["exam"] = json.loads(data.get("exam_json") or "{}")
    except json.JSONDecodeError:
        data["exam"] = {}
    data["exam_complete"] = bool(data.get("exam_complete"))
    data["no_extraction"] = bool(data.get("no_extraction"))  # NEW-87
    data["no_exam"] = bool(data.get("no_exam"))  # NEW-134
    data["effective_volume"], data["effective_scale"] = effective_volume(conn, row)
    case = conn.execute("SELECT examiner_role, icac FROM cases WHERE id = ?", (data.get("case_id"),)).fetchone()
    if case:
        data["examiner_role"] = case["examiner_role"] or ""
        data["icac"] = case["icac"] or data.get("icac") or "No"
    data["intake_date"], data["intake_source"] = effective_intake(conn, case, row)  # NEW-45
    data["intake_from_person"] = first_intake_officer(conn, data["id"])  # NEW-136
    data["photos"] = item_photos(conn, data["id"])  # NEW-46
    data["custody_description"] = item_text.custody_description(data)  # NEW-117: as on the custody forms
    return data


def setup_needed(conn) -> bool:
    return not setting(conn, "examiner_name", "").strip() or not setting(conn, "vault_path", "").strip()


def folder_input(raw, what: str = "templates folder") -> Path:
    """NEW-47: a folder typed or pasted by the user, cleaned the way Windows users paste it: spaces and the quotes that
    Explorer's 'Copy as path' adds are dropped, %USERPROFILE%-style variables and ~ are expanded. Only a full path is
    accepted, so the setting never depends on the folder the program happened to start in."""
    text = str(raw or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    if not text:
        raise ValueError(f"Enter the {what}.")
    folder = Path(os.path.expandvars(text)).expanduser()
    if not folder.is_absolute():
        example = "C:\\DFR\\Templates" if sys.platform == "win32" else "/home/you/DFR Templates"
        raise ValueError(f"Enter the full path of the {what} (for example {example}), or use Browse.")
    if folder.exists() and not folder.is_dir():
        raise ValueError(f"{folder} is a file, not a folder.")
    return folder


def use_templates_folder(conn, raw, copy_current: bool = False) -> dict:
    """NEW-47: Settings > Templates. Switch report writing to another templates folder. The official templates that are
    missing there are added; with copy_current the .docx templates of the current folder are copied over first (a file
    of the same name already there is kept). The old folder is never moved or deleted."""
    dest = folder_input(raw)
    current = templates_folder(conn)
    same = current.exists() and dest.exists() and os.path.normcase(str(current.resolve())) == os.path.normcase(str(dest.resolve()))
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"Could not create {dest}: {exc.strerror or exc}.") from None
    copied, kept = [], []
    if copy_current and not same and current.is_dir():
        for path in sorted(current.glob("*.docx")):
            if path.name.startswith("~$"):  # Word's lock file of an open template
                continue
            target = dest / path.name
            if target.exists():
                kept.append(path.name)
                continue
            try:
                shutil.copy2(path, target)
            except OSError as exc:
                raise ValueError(f"Could not copy {path.name} to {dest}: {exc.strerror or exc}. Nothing was changed.") from None
            copied.append(path.name)
    skipped = set(json_list(conn, "removed_templates", []))
    ensure_templates(dest, skipped)
    set_setting(conn, "templates_path", str(dest))
    conn.commit()
    return {**public_settings(conn), "copied": copied, "kept": kept, "previous_dir": "" if same else str(current)}


def templates_folder(conn) -> Path:
    raw = setting(conn, "templates_path", "")
    folder = Path(raw).expanduser() if raw else BUNDLE / "Templates"
    skipped = set(json_list(conn, "removed_templates", []))
    return ensure_templates(folder, skipped)


# NEW-61: where Write report saves the written DFR reports. Two settings (no schema change): report_location is
# "vault" (default: the item's Reports folder in the case folder, as before) or "custom" (every report straight into
# report_folder). They live in this desk's database (in %LOCALAPPDATA%, like vault_path and templates_path), so the
# choice is per computer / Windows user: a shared vault never imposes one examiner's folder (or drive letter) on another.
# The folder is kept when the user goes back to the default, so switching back to it is one click.
class ReportFolderUnavailable(Exception):
    """The custom report folder is missing or cannot be written to (e.g. an offline network drive)."""

    def __init__(self, message: str, folder: str):
        super().__init__(message)
        self.folder = folder


def report_location(conn) -> str:
    return "custom" if setting(conn, "report_location", "") == "custom" and setting(conn, "report_folder", "").strip() else "vault"


def folder_problem(folder: Path) -> str:
    """'' when files can be written in the folder; otherwise a plain reason. Nothing is left behind by the check."""
    try:
        if not folder.exists():
            return f"The report folder {folder} does not exist (or its drive is not connected)."
        if not folder.is_dir():
            return f"{folder} is a file, not a folder."
        probe = folder / f".dfr-write-check-{os.getpid()}-{threading.get_ident()}.tmp"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        return f"DFR Manager cannot save files in the report folder {folder} ({exc.strerror or exc})."
    return ""


def usable_report_folder(raw) -> Path:
    """NEW-61 / NEW-74: one check for a report folder chosen by the user, used by Settings > Vault > Report save
    location and by Change... in the Write report dialog: a full path (Copy as path quotes dropped), created when
    missing, and DFR Manager must be able to save files in it. ValueError with a plain reason otherwise."""
    folder = folder_input(raw, "report folder")
    if not folder.exists():
        try:
            folder.mkdir(parents=True)
        except OSError as exc:
            raise ValueError(f"Could not create {folder}: {exc.strerror or exc}. Check that the drive is connected, or choose another folder.") from None
    problem = folder_problem(folder)
    if problem:
        raise ValueError(problem + " Choose another folder.")
    return folder


def set_report_folder(conn, mode: str, raw: str = "") -> dict:
    """NEW-61: Settings > Vault > Report save location."""
    if mode not in ("vault", "custom"):
        raise ValueError("Choose Default (vault) or Custom folder.")
    if mode == "vault":
        set_setting(conn, "report_location", "vault")
        conn.commit()
        return public_settings(conn)
    folder = usable_report_folder(raw)
    set_setting(conn, "report_folder", str(folder))
    set_setting(conn, "report_location", "custom")
    conn.commit()
    return public_settings(conn)


def report_target(conn, case, evidence, filename: str, options: dict) -> tuple[Path, bool]:
    """NEW-61: where this report goes. Returns (path, custom). Custom folder: never overwritten, a name in use gets
    ' (2)'. options['save_to'] == 'vault' saves to the vault default this once (after the folder was unavailable).
    NEW-74: options['folder'] is a folder chosen for this one report in the Write report dialog (Change...); it is
    used like the custom folder (never overwritten) and checked the same way as the NEW-61 setting."""
    name = safe_name(filename, 150)
    chosen = str(options.get("folder") or "").strip()
    if chosen and options.get("save_to") != "vault":
        folder = folder_input(chosen, "report folder")
        if not folder.exists():
            try:
                folder.mkdir(parents=True)
            except OSError:
                pass  # reported just below as unavailable
        problem = folder_problem(folder)
        if problem:
            raise ReportFolderUnavailable(problem, str(folder))
        return unique_target(folder, name), True
    if report_location(conn) == "custom" and options.get("save_to") != "vault":
        folder = Path(setting(conn, "report_folder", ""))
        problem = folder_problem(folder)
        if problem:
            raise ReportFolderUnavailable(problem, str(folder))
        return unique_target(folder, name), True
    reports = item_folder(conn, case, evidence) / "Reports"
    reports.mkdir(parents=True, exist_ok=True)
    return reports / name, False


def open_location(conn, what: str, case=None, evidence=None) -> Path:
    """NEW-62: the 'Open folder' buttons. The folder is worked out here from the case / item id and the settings, never
    taken from a path sent by the page, and it must be inside the vault or be the configured report folder.
    what: 'case' (the case folder), 'item' (the item folder), 'reports' (where this item's reports are written: its
    Reports folder in the vault, or the custom report folder; without an item: the custom folder, else the vault)."""
    custom = report_location(conn) == "custom"
    report_folder = Path(setting(conn, "report_folder", "")) if custom else None
    if what == "case":
        target = case_folder(conn, case)
    elif what == "item":
        target = item_folder(conn, case, evidence)
    elif what == "reports" and custom:
        if not report_folder.is_dir():
            raise ValueError(f"The report folder {report_folder} does not exist (or its drive is not connected). "
                             "Connect it, or choose another folder in Settings > Vault > Report save location.")
        target = report_folder
    elif what == "reports" and evidence is not None:
        target = item_folder(conn, case, evidence) / "Reports"
        target.mkdir(parents=True, exist_ok=True)
    elif what == "reports":
        target = vault_root(conn)
        target.mkdir(parents=True, exist_ok=True)
    else:
        raise ValueError("Unknown folder.")
    allowed = [vault_root(conn).resolve()] + ([report_folder.resolve()] if custom else [])
    if not any(target.resolve() == root or target.resolve().is_relative_to(root) for root in allowed):
        raise ValueError("That folder is outside the vault.")
    open_path(str(target))
    return target


def public_settings(conn) -> dict:
    agency = setting(conn, "agency", "")
    return {
        "examiner_name": setting(conn, "examiner_name", ""),
        "examiner_title": setting(conn, "examiner_title", "Detective"),
        "initials": setting(conn, "initials", ""),
        "agency": agency,
        "agency_lines": split_agency(agency),
        "location": setting(conn, "location", ""),
        "vault_path": setting(conn, "vault_path", ""),
        "vault_name": setting(conn, "vault_name", "") or Path(setting(conn, "vault_path", "") or "vault").name,
        "templates_path": setting(conn, "templates_path", ""),
        "report_location": report_location(conn),  # NEW-61
        "report_folder": setting(conn, "report_folder", ""),
        "has_logo": logo_mime() is not None,
        "custody_pdf_note": "" if custody_pdf_ready() else REPORTLAB_MISSING,
        **sync_info(conn),  # NEW-111
        "titles": title_rows(conn),
        "agencies": agency_rows(conn),
        "providers": json_list(conn, "providers", []),
        "templates_dir": str(templates_folder(conn)),
        "theme": setting(conn, "theme", "light"),
        "dfr_prefix": setting(conn, "dfr_prefix", "DFR"),
        "dfr_year": setting(conn, "dfr_year", "Yes"),
        "dfr_hyphen": setting(conn, "dfr_hyphen", "Yes"),
        "dfr_digits": setting(conn, "dfr_digits", "3"),
        "dfr_suffix": setting(conn, "dfr_suffix", "initials"),
        "dfr_suffix_text": setting(conn, "dfr_suffix_text", ""),
        "dfr_example": format_dfr(conn, date.today().year, 1),
        "case_template": case_template(conn)[0],
        "case_prefix": case_template(conn)[1],
        "case_suffix": case_template(conn)[2],
        "case_example": format_case(*case_template(conn), date.today().year, 1),
        "last_case_subfolder": setting(conn, "last_case_subfolder", ""),
        **about_info(conn),
    }


def about_info(conn) -> dict:
    """NEW-30: Settings > About."""
    backups = sorted((DATA / "backups").glob("*.db"), key=lambda p: p.stat().st_mtime) if (DATA / "backups").is_dir() else []
    try:
        schema = conn.execute("SELECT coalesce(max(version), 0) FROM schema_version").fetchone()[0]
    except sqlite3.OperationalError:
        schema = 0
    autos = list_auto_backups()
    return {"app_name": APP_NAME, "app_title": APP_TITLE, "app_version": APP_VERSION, "schema_version": schema, "data_dir": str(DATA), "data_kind": DATA_KIND,
            "program_dir": str(ROOT), "frozen": bool(getattr(sys, "frozen", False)),
            "last_auto_backup": backups[-1].name if backups else "", "desk_id": setting(conn, "desk_id", ""),
            "recovery_note": RECOVERY_NOTE, "pre_restore_backups": [p.name for p in pre_restore_copies()[:5]],
            "auto_backup_dir": str(auto_backup_dir()), "auto_backups": autos,
            "last_background_backup": autos[0]["at"] if autos else ""}


def apply_setup(conn, body: dict):
    name = (body.get("examiner_name") or "").strip()
    vault = (body.get("vault_path") or "").strip()
    if not name:
        raise ValueError("Examiner name is required.")
    if not vault:
        raise ValueError("Choose a vault folder.")
    if not (body.get("templates_path") or "").strip():
        raise ValueError("Choose a templates folder.")
    Path(vault).expanduser().mkdir(parents=True, exist_ok=True)
    set_setting(conn, "examiner_name", name)
    set_setting(conn, "examiner_title", (body.get("examiner_title") or "Detective").strip())
    set_setting(conn, "initials", initials_of(body.get("initials") or ""))
    set_setting(conn, "agency", (body.get("agency") or "").strip())
    set_setting(conn, "location", (body.get("location") or "").strip())
    set_setting(conn, "vault_path", str(Path(vault).expanduser()))
    set_setting(conn, "vault_name", Path(vault).name)
    chosen = folder_input(body.get("templates_path"))  # NEW-47: a full path, quotes from 'Copy as path' dropped
    chosen.mkdir(parents=True, exist_ok=True)
    ensure_templates(chosen)
    set_setting(conn, "templates_path", str(chosen))
    remember_title(conn, setting(conn, "examiner_title", ""))
    if not title_rows(conn):
        save_titles(conn, DEFAULT_TITLES)


def save_drives(conn, evidence_id: int, drives: list):
    conn.execute("DELETE FROM drives WHERE evidence_id = ?", (evidence_id,))
    for drive in drives or []:
        volume, scale = clean_volume(drive.get("volume"), drive.get("scale"), "Drive volume")
        drive = {**drive, "volume": volume, "scale": scale}
        conn.execute(
            """INSERT INTO drives(evidence_id, make, model, serial, volume, scale, encrypted, password)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                evidence_id,
                drive.get("make") or "",
                drive.get("model") or "",
                drive.get("serial") or "",
                drive.get("volume") or "",
                drive.get("scale") or "GB",
                drive.get("encrypted") or "No",
                drive.get("password") or "",
            ),
        )


def save_evidence(conn, body: dict, evidence_id: int | None = None) -> dict:
    case_id = int(body.get("case_id") or 0)
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
    if not case:
        raise ValueError("Choose a case for this evidence item.")
    year = int((case["request_date"] or today())[:4] or date.today().year)
    initials = setting(conn, "initials", "")
    requested = (body.get("evidence_number") or "").strip()
    if evidence_id:
        current = conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
        if not current:
            raise ValueError("That evidence item was not found.")
        number, seq, item_year = current["evidence_number"], current["seq"], current["year"]
        if requested and requested != current["evidence_number"]:
            seq = parse_dfr(conn, requested, item_year)
            number = format_dfr(conn, item_year, seq)
            taken = conn.execute("SELECT id FROM evidence WHERE (evidence_number = ? OR (year = ? AND seq = ?)) AND id != ?", (number, item_year, seq, evidence_id)).fetchone()
            if taken:
                raise ValueError("That DFR number is already in use.")
        complete = current["exam_complete"] if "exam_complete" not in body else (1 if body.get("exam_complete") in (True, 1, "1", "Yes", "yes") else 0)
    else:
        if requested:
            seq = parse_dfr(conn, requested, year)
            number = format_dfr(conn, year, seq)
            taken = conn.execute("SELECT id FROM evidence WHERE evidence_number = ? OR (year = ? AND seq = ?)", (number, year, seq)).fetchone()
            if taken:
                raise ValueError("That DFR number is already in use.")
        else:
            seq, number = next_dfr(conn, year, initials)
        item_year = year
        complete = 1 if body.get("exam_complete") in (True, 1, "1", "Yes", "yes") else 0
    if (body.get("evidence_type") or "") == "Loose Drive":  # NEW-36: older clients/backups
        body = {**body, "evidence_type": "Storage Device", "device_type": "Loose Hard Drive"}
    check_choice("Evidence type", body.get("evidence_type") or "Etech", EVIDENCE_TYPES)
    check_choice("Priority", body.get("priority") or "Normal", PRIORITIES)
    # NEW-36: SIM / memory card stay blank until the examiner picks Yes or No; condition is one of four (optional on save).
    check_choice("Device condition", body.get("device_condition") or "", [""] + CONDITIONS)
    check_choice("Legal", body.get("legal") or "", [""] + LEGAL)
    check_choice("Search limit", body.get("warrant_limited") or "No", ["Yes", "No"])
    payload = {
        "case_id": case_id,
        "evidence_number": number,
        "year": item_year,
        "seq": seq,
        "evidence_type": body.get("evidence_type") or "Etech",
        "other_type": body.get("other_type") or "",
        "icac": (case["icac"] if "icac" in case.keys() else "") or "No",
        "exam_complete": complete,
        "priority": body.get("priority") or "Normal",
        # NEW-37: one Owner for every type (an older client's SW 'account_owner' fills an empty Owner)
        "owner": body.get("owner") or body.get("account_owner") or "",
        "legal": body.get("legal") or "",
        "warrant_limited": body.get("warrant_limited") or "No",
        "warrant_start": parse_date(body.get("warrant_start")),
        "warrant_end": parse_date(body.get("warrant_end")),
        "make": body.get("make") or "",
        "model": body.get("model") or "",
        "color": body.get("color") or "",
        "phone_number": body.get("phone_number") or "",
        "serial": body.get("serial") or "",
        "imei": body.get("imei") or "",
        "volume": clean_volume(body.get("volume"), body.get("scale"))[0],
        "scale": clean_volume(body.get("volume"), body.get("scale"))[1],
        "display_name": body.get("display_name") or "",
        "account_identifier": body.get("account_identifier") or "",
        "memory_card": body.get("memory_card") or "",
        "card_make": body.get("card_make") or "",
        "card_capacity": clean_volume(body.get("card_capacity"), body.get("card_scale"), "Card volume")[0],
        "card_scale": clean_volume(body.get("card_capacity"), body.get("card_scale"), "Card volume")[1],
        "agency_number": body.get("agency_number") or "",
        "sim_card": body.get("sim_card") or "",
        "device_condition": body.get("device_condition") or "",
        "iccid": body.get("iccid") or "",
        "carrier": body.get("carrier") or "",
        "os_version": body.get("os_version") or "",
        "airplane_mode": body.get("airplane_mode") or "",
        "password": body.get("password") or "",
        "brute_force": body.get("brute_force") or "",
        "device_type": body.get("device_type") or "",
        "install_date": parse_date(body.get("install_date")),
        "recovered": body.get("recovered") or "No",
        "encrypted": body.get("encrypted") or "No",
        "encrypt_password": body.get("encrypt_password") or "",
        "provider": body.get("provider") or "",
        "decrypt_password": body.get("decrypt_password") or "",
        # NEW-67: SW Data's Original / Working copy locations; a client that does not send them keeps what is stored
        "original_path": clean_location(body["original_path"]) if "original_path" in body else (current["original_path"] if evidence_id else ""),
        "working_path": clean_location(body["working_path"]) if "working_path" in body else (current["working_path"] if evidence_id else ""),
        # NEW-87: keep the stored flag when a client (or another form) does not send it
        "no_extraction": (1 if body.get("no_extraction") in (True, 1, "1", "Yes", "yes") else 0) if "no_extraction" in body else (int(current["no_extraction"] or 0) if evidence_id else 0),
        # NEW-134: No exam conducted, kept the same way
        "no_exam": (1 if body.get("no_exam") in (True, 1, "1", "Yes", "yes") else 0) if "no_exam" in body else (int(current["no_exam"] or 0) if evidence_id else 0),
        "warrant_served": parse_date(body.get("warrant_served")),
        "data_returned": parse_date(body.get("data_returned")),
        "received_from": body.get("received_from") or "",
        "received_by": body.get("received_by") or "",
        "notes": body.get("notes") or "",
        "checklist_platform": body.get("checklist_platform") or "",
        "checklist_json": json.dumps(body.get("checklist") if "checklist" in body else json.loads((conn.execute("SELECT checklist_json FROM evidence WHERE id = ?", (evidence_id,)).fetchone() or {"checklist_json": "[]"})["checklist_json"] or "[]") if evidence_id else []),
        "exam_json": json.dumps(body.get("exam") if "exam" in body else json.loads((conn.execute("SELECT exam_json FROM evidence WHERE id = ?", (evidence_id,)).fetchone() or {"exam_json": "{}"})["exam_json"] or "{}") if evidence_id else {}),
        "status": "Complete" if complete else "Open",
        "updated": now(),
    }
    if not evidence_id:
        apply_case_template_defaults(conn, case, body, payload)
    folder_result = None
    if evidence_id:
        old_case = conn.execute("SELECT * FROM cases WHERE id = ?", (current["case_id"],)).fetchone()
        # NEW-96: the item keeps its folder name when it moves to another case; a new DFR number, make or model renames
        # the folder only when the page asked for it (rename_folder, after the examiner confirmed); otherwise the
        # field change is saved and the old folder name is kept. An item without a folder on disk just takes the new name.
        old_name = item_folder_of(current)
        if current["case_id"] != case_id:
            move_folder(conn, item_path(conn, old_case, current), item_path(conn, case, current))
        new_name = item_folder_name(number, payload["make"], payload["model"])
        named_from_changed = (number, (payload["make"] or "").strip(), (payload["model"] or "").strip()) != \
            (current["evidence_number"], (current["make"] or "").strip(), (current["model"] or "").strip())
        # only an edit of the DFR number, make or model renames (other saves never touch an older item's folder name)
        if named_from_changed and new_name != old_name:
            on_disk = item_path(conn, case, current).is_dir()
            want = body.get("rename_folder", True) not in (False, 0, "0", "no", "No", "false")
            if not on_disk:
                conn.execute("UPDATE evidence SET folder = ? WHERE id = ?", (new_name, evidence_id))
            elif want:
                try:
                    folder_result = rename_item_folder(conn, case, evidence_id, old_name, new_name)
                    # the form sent the paths it showed (inside the old folder): save them at the new place
                    pairs = folder_pairs(Path(folder_result["from"]), Path(folder_result["to"]))
                    for key in ("original_path", "working_path"):
                        if key in payload:
                            payload[key] = remap_under(payload[key], pairs)
                    if payload.get("exam_json"):
                        payload["exam_json"] = json.dumps(remap_under(json.loads(payload["exam_json"]), pairs))
                except FolderRenameError as exc:
                    folder_result = {"renamed": False, "from": str(item_path(conn, case, current)), "to": str(item_path(conn, case, new_name)), "error": str(exc)}
            else:
                folder_result = {"renamed": False, "kept": True, "from": str(item_path(conn, case, current)), "to": str(item_path(conn, case, new_name))}
                log_folder_rename({"evidence_id": evidence_id, "from": folder_result["from"], "to": folder_result["to"], "result": "kept (the examiner chose to keep the old name)"})
        if current["evidence_number"] != number or current["case_id"] != case_id:
            conn.execute(
                "UPDATE tasks SET title = ?, case_id = ?, updated = ? WHERE case_id = ? AND title = ?",
                (f"Complete {number} Report", case_id, now(), current["case_id"], f"Complete {current['evidence_number']} Report"),
            )
            conn.execute("UPDATE files SET case_id = ? WHERE evidence_id = ?", (case_id, evidence_id))
        assignments = ", ".join(f"{key} = :{key}" for key in payload)
        payload["id"] = evidence_id
        conn.execute(f"UPDATE evidence SET {assignments} WHERE id = :id", payload)
    else:
        payload["created"] = now()
        payload["folder"] = item_folder_name(number, payload["make"], payload["model"])  # NEW-96: '<DFR number> <Make Model>'
        columns = ", ".join(payload)
        marks = ", ".join(f":{key}" for key in payload)
        cur = conn.execute(f"INSERT INTO evidence({columns}) VALUES({marks})", payload)
        evidence_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO tasks(case_id, title, done, created, updated) VALUES(?,?,0,?,?)",
            (case_id, f"Complete {number} Report", now(), now()),
        )
    save_drives(conn, evidence_id, body.get("drives") or [])
    if payload["provider"]:
        remember(conn, "providers", payload["provider"], [])
    row = conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
    result = evidence_dict(conn, row)
    if folder_result is not None:
        result["folder_rename"] = folder_result
    return result


def planned_item_folder(conn, evidence_id: int, body: dict) -> dict:
    """NEW-96: what Save would do to the item's folder (for the confirm prompt): its name now, the name the new DFR number /
    make / model give, and whether there is a folder on disk to rename."""
    current = conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
    if not current:
        raise NotFound("Evidence item not found.")
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(body.get("case_id") or current["case_id"]),)).fetchone() \
        or conn.execute("SELECT * FROM cases WHERE id = ?", (current["case_id"],)).fetchone()
    number = current["evidence_number"]
    requested = str(body.get("evidence_number") or "").strip()
    if requested and requested != number:
        try:
            number = format_dfr(conn, current["year"], parse_dfr(conn, requested, current["year"]))
        except ValueError:
            number = current["evidence_number"]
    make = body["make"] if "make" in body else current["make"]
    model = body["model"] if "model" in body else current["model"]
    old_name, new_name = item_folder_of(current), item_folder_name(number, make or "", model or "")
    old_case = conn.execute("SELECT * FROM cases WHERE id = ?", (current["case_id"],)).fetchone()
    exists = item_path(conn, old_case, current).is_dir()
    changed = (number, (make or "").strip(), (model or "").strip()) != (current["evidence_number"], (current["make"] or "").strip(), (current["model"] or "").strip())
    return {"current": old_name, "proposed": new_name, "exists": exists, "rename": exists and changed and new_name != old_name,
            "current_path": str(item_path(conn, case, current)), "proposed_path": str(item_path(conn, case, new_name))}


CONTACT_FIELDS = ("name", "title", "agency", "email", "phone")


def recent_templates(conn) -> dict:
    """NEW-42: the template last used to write a report, per template type ('mobile', 'computer', 'storage', 'sw')."""
    try:
        data = json.loads(setting(conn, "recent_report_templates", "") or "{}")
    except json.JSONDecodeError:
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def remember_template(conn, kind: str, name: str) -> None:
    from report_engine import TEMPLATE_TYPES, template_matches
    name = Path(name or "").name
    if not name or not template_matches(name, kind):
        return
    data = recent_templates(conn)
    data[TEMPLATE_TYPES[kind]] = name
    set_setting(conn, "recent_report_templates", json.dumps(data))


def contact_dict(row) -> dict:
    return {key: row[key] for key in ("id", *CONTACT_FIELDS, "created", "updated")} if row else {}


def list_contacts(conn) -> list:
    """NEW-39: saved request officer contacts, by name, then agency, so same-name contacts sit together."""
    return [contact_dict(row) for row in conn.execute(
        "SELECT * FROM officer_contacts ORDER BY name COLLATE NOCASE, agency COLLATE NOCASE, email COLLATE NOCASE, id")]


def _contact_values(body: dict) -> dict:
    values = {key: str(body.get(key) or "").strip() for key in CONTACT_FIELDS}
    if not values["name"]:
        raise ValueError("Enter the officer's name.")
    if any(len(value) > 300 for value in values.values()):
        raise ValueError("A contact field is too long (300 characters at most).")
    return values


def insert_contact(conn, values: dict) -> int:
    stamp = now()
    cur = conn.execute("INSERT INTO officer_contacts(name, title, agency, email, phone, created, updated) VALUES(?,?,?,?,?,?,?)",
                       (values["name"], values["title"], values["agency"], values["email"], values["phone"], stamp, stamp))
    return int(cur.lastrowid)


def update_contact(conn, contact_id: int, values: dict) -> None:
    """Changes the saved contact only. Cases keep their own copy of the officer details, so no case is rewritten."""
    conn.execute("UPDATE officer_contacts SET name = ?, title = ?, agency = ?, email = ?, phone = ?, updated = ? WHERE id = ?",
                 (values["name"], values["title"], values["agency"], values["email"], values["phone"], now(), contact_id))


def find_identical_contact(conn, values: dict):
    key = _contact_key(values["name"], values["agency"], values["email"], values["phone"])
    for row in conn.execute("SELECT * FROM officer_contacts WHERE trim(name) = ? COLLATE NOCASE ORDER BY id", (values["name"],)):
        if _contact_key(row["name"], row["agency"], row["email"], row["phone"]) == key:
            return row
    return None


def sync_officer_contact(conn, payload: dict, contact_id, action: str):
    """NEW-39: which saved contact a case's request officer is. contact_id is the contact picked in the form (if any);
    action is what the user chose when they changed its details: 'update' (this contact gets the new details) or 'new'
    (same name, different person: a new contact). With no contact picked, a contact with identical details is reused and
    otherwise one is created silently. Returns the contact id, or None when there is no officer name."""
    action = (action or "").strip().lower()
    if action not in ("", "update", "new"):
        raise ValueError("Unknown contact choice.")
    values = {"name": (payload["request_officer_name"] or "").strip(), "title": (payload["request_officer_title"] or "").strip(),
              "agency": (payload["request_agency"] or "").strip(), "email": (payload["email"] or "").strip(), "phone": (payload["phone"] or "").strip()}
    if not values["name"]:
        return None
    contact = None
    try:
        contact_id = int(contact_id) if contact_id not in (None, "") else None
    except (TypeError, ValueError):
        contact_id = None
    if contact_id:
        contact = conn.execute("SELECT * FROM officer_contacts WHERE id = ?", (contact_id,)).fetchone()
        if contact and contact["name"].strip().lower() != values["name"].lower():
            contact = None  # the name was changed after picking: this is someone else
    if contact and action == "update":
        update_contact(conn, contact["id"], values)
        return contact["id"]
    if contact and action != "new":
        return contact["id"]
    same = find_identical_contact(conn, values)
    if same:
        return same["id"]
    return insert_contact(conn, values)


def record_case_status(conn, case, op: str, reason: str = "", closed_on: str = "") -> dict:
    """NEW-144: one close / reopen event (at, op, case, reason, the close date at the event, the examiner, the app version)
    in case_status_audit and as a JSON line in case-status-audit.log. The caller commits."""
    line = {"at": now(), "op": op, "case_id": case["id"], "case_number": case["case_number"] or "",
            "reason": (reason or "").strip()[:1000], "closed_on": closed_on or "",
            "examiner": setting(conn, "examiner_name", ""), "app_version": APP_VERSION}
    conn.execute("INSERT INTO case_status_audit(at, op, case_id, case_number, reason, closed_on, examiner, app_version) VALUES(?,?,?,?,?,?,?,?)",
                 (line["at"], op, line["case_id"], line["case_number"], line["reason"], line["closed_on"], line["examiner"], line["app_version"]))
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "case-status-audit.log", "a", encoding="utf-8") as log:
            log.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return line


def case_status_history(conn, case_id: int) -> list[dict]:
    return [dict(row) for row in conn.execute("SELECT * FROM case_status_audit WHERE case_id = ? ORDER BY id DESC", (case_id,))]


def close_case_row(conn, case, reason: str = "") -> None:
    """NEW-144: the one way a case is closed (Close Case, and the Edit case Status box). Closed already: nothing changes
    (the close date stays). The close date is today's date; an earlier close stays in the history."""
    if (case["status"] or "") == "Closed":
        if not (case["closed_on"] or ""):
            conn.execute("UPDATE cases SET closed_on = ? WHERE id = ?", (today(), case["id"]))
        return
    closed_on = today()
    conn.execute("UPDATE cases SET status = 'Closed', closed_on = ?, updated = ? WHERE id = ?", (closed_on, now(), case["id"]))
    record_case_status(conn, case, "close", reason, closed_on)


def reopen_case_row(conn, case, reason: str = "") -> None:
    """NEW-144: the one way a closed case is opened again (Reopen Case, and the Edit case Status box). The close date
    it had is kept in the history, not on the case."""
    if (case["status"] or "") != "Closed":
        raise ValueError("This case is already open.")
    conn.execute("UPDATE cases SET status = 'Open', closed_on = NULL, updated = ? WHERE id = ?", (now(), case["id"]))
    record_case_status(conn, case, "reopen", reason, case["closed_on"] or "")


def save_case(conn, body: dict, case_id: int | None = None, contacts: bool = True) -> dict:
    number = (body.get("case_number") or "").strip()
    if not number:
        raise ValueError("Case number is required.")
    if len(number) > 100:
        raise ValueError("Case number is too long (100 characters at most).")
    clash = conn.execute(
        "SELECT case_number FROM cases WHERE case_number = ? COLLATE NOCASE AND id != ?",
        (number, case_id or 0),
    ).fetchone()
    if clash:
        raise ValueError(f"Case number {clash['case_number']} already exists. Case numbers must be unique (ignoring upper/lower case).")
    role = body.get("examiner_role") or "Assisting"
    agency = body.get("request_agency") or ""
    title = body.get("request_officer_title") or ""
    officer = body.get("request_officer_name") or ""
    if role == "Investigator":
        agency = agency or setting(conn, "agency", "")
        title = title or setting(conn, "examiner_title", "")
        officer = officer or setting(conn, "examiner_name", "")
    payload = {
        "case_number": number,
        "title": body.get("title") or "",
        "status": case_status(body.get("status")),  # NEW-50: "On hold" -> Open
        "priority": body.get("priority") or "Normal",
        "examiner": body.get("examiner") or setting(conn, "examiner_name", ""),
        "examiner_role": role,
        "request_agency": agency,
        "request_city": body.get("request_city") or "",
        "suspect_name": (body.get("suspect_name") or "").strip(),
        "request_officer_title": title,
        "request_officer_name": officer,
        "phone": body.get("phone") or "",
        "email": body.get("email") or "",
        "request_date": parse_date(body.get("request_date")),
        "crime": body.get("crime") or "",
        "icac": body.get("icac") or "No",
        "exam_notes": body.get("exam_notes") or "",
        "updated": now(),
    }
    if payload["crime"] and payload["crime"] not in CRIMES:
        raise ValueError("Crime must come from the DFR Tracker list.")
    check_choice("Status", payload["status"], CASE_STATUSES)
    check_choice("Priority", payload["priority"], PRIORITIES)
    check_choice("Examiner role", payload["examiner_role"], ROLES)
    check_choice("ICAC", payload["icac"], ["Yes", "No"])
    if contacts:
        # NEW-39: the case keeps its own copy of the officer details; officer_contact_id only says which saved contact it was.
        payload["officer_contact_id"] = sync_officer_contact(conn, payload, body.get("officer_contact_id"), body.get("contact_action"))
    if case_id:
        before = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if not before:
            raise NotFound("Case not found.")
        old_relative = case_relative(before)
        parent = clean_subfolder(body["subfolder"]) if "subfolder" in body else old_relative.rpartition("/")[0]
        if parent and (parent.lower() == old_relative.lower() or parent.lower().startswith(old_relative.lower() + "/")):
            raise ValueError("A case folder can't be moved into itself. Choose a folder outside this case's folder.")
        payload["folder"] = "/".join(part for part in (parent, safe_name(number)) if part)
        if payload["folder"] != old_relative:
            root = vault_root(conn)
            move_folder(conn, case_path(conn, before), inside(root, root.joinpath(*payload["folder"].split("/"))))
        # NEW-36 / NEW-144: the status goes through close_case_row / reopen_case_row after the save (history); the date is set there.
        wanted_status = payload["status"]
        payload["status"] = before["status"] or "Open"
        payload.pop("closed_on", None)
        if "case_template_id" in body:
            tid = body.get("case_template_id")
            payload["case_template_id"] = int(tid) if tid else None
            if payload["case_template_id"] and not conn.execute("SELECT 1 FROM case_templates WHERE id = ?", (payload["case_template_id"],)).fetchone():
                raise ValueError("That case template was not found.")
        payload["id"] = case_id
        assignments = ", ".join(f"{key} = :{key}" for key in payload if key != "id")
        conn.execute(f"UPDATE cases SET {assignments} WHERE id = :id", payload)
        changed = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if wanted_status == "Closed":
            close_case_row(conn, changed, str(body.get("status_reason") or ""))
        elif (changed["status"] or "") == "Closed":
            reopen_case_row(conn, changed, str(body.get("status_reason") or ""))
        payload["status"] = wanted_status
    else:
        # NEW-36: a new case goes into the vault subfolder typed in the form (the last one used is suggested next time).
        parent = clean_subfolder(body.get("subfolder") if "subfolder" in body else setting(conn, "last_case_subfolder", ""))
        payload["folder"] = "/".join(part for part in (parent, safe_name(number)) if part)
        payload["closed_on"] = today() if payload["status"] == "Closed" else None
        set_setting(conn, "last_case_subfolder", parent)
        if body.get("case_template_id"):
            tid = int(body["case_template_id"])
            tmpl = conn.execute("SELECT * FROM case_templates WHERE id = ?", (tid,)).fetchone()
            if not tmpl:
                raise ValueError("That case template was not found.")
            payload["case_template_id"] = tid
            # fill omitted / blank fields from the template; the form usually sends the filled values, the API can send only the id
            # use the request body, not the already-defaulted payload (icac defaults to No if omitted)
            for key in ("request_agency", "request_city", "crime", "examiner_role", "priority", "icac", "exam_notes", "request_officer_title"):
                raw = body.get(key)
                if (raw is None or (isinstance(raw, str) and not raw.strip())) and (tmpl[key] or ""):
                    payload[key] = tmpl[key]
            # Investigator role still fills agency / officer from the examiner settings when those stay blank
            if payload.get("examiner_role") == "Investigator":
                payload["request_agency"] = payload.get("request_agency") or setting(conn, "agency", "")
                payload["request_officer_title"] = payload.get("request_officer_title") or setting(conn, "examiner_title", "")
                payload["request_officer_name"] = payload.get("request_officer_name") or setting(conn, "examiner_name", "")
        payload["created"] = now()
        columns = ", ".join(payload)
        marks = ", ".join(f":{key}" for key in payload)
        cur = conn.execute(f"INSERT INTO cases({columns}) VALUES({marks})", payload)
        case_id = int(cur.lastrowid)
    conn.execute("UPDATE evidence SET icac = ? WHERE case_id = ?", (payload["icac"], case_id))
    sync_cvip_task(conn, case_id, payload["icac"])
    remember_agency(conn, payload["request_agency"])
    remember_title(conn, payload["request_officer_title"])
    return case_dict(conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone())


def _bring_window_forward(title: str):
    if sys.platform != "win32" or not title:
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if title.lower() in buf.value.lower():
            found.append(hwnd)
            return False
        return True

    for _ in range(8):
        found.clear()
        user32.EnumWindows(visit, 0)
        if found:
            break
        time.sleep(0.15)
    if not found:
        return
    hwnd = found[0]
    foreground = user32.GetForegroundWindow()
    current = kernel32.GetCurrentThreadId()
    other = user32.GetWindowThreadProcessId(foreground, None)
    user32.AttachThreadInput(current, other, True)
    user32.ShowWindow(hwnd, 9)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    user32.AttachThreadInput(current, other, False)


def open_path(path: str):
    target = Path(path)
    if not target.exists() and str(path or "").strip() and not Path(path).is_absolute():
        # NEW-86: Legal Docs paths are vault-relative
        try:
            alt = stored_path(connect(), path)
        except Exception:
            alt = None
        if alt is not None and alt.exists():
            target = alt
    if not target.exists():
        raise ValueError("That path was not found.")
    hook = os.environ.get("DFR_TEST_OPEN_LOG")
    if hook:  # automated tests only: record what Explorer would have opened instead of opening it
        with open(hook, "a", encoding="utf-8") as log:
            log.write(json.dumps({"path": str(target)}) + "\n")
        return
    if sys.platform == "win32":
        if target.is_file():
            subprocess.Popen(["explorer", "/select,", str(target)])
            title = target.parent.name
        else:
            subprocess.Popen(["explorer", str(target)])
            title = target.name
        _bring_window_forward(title)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


LAST_PICKER = ""  # NEW-38: which picker answered the last Browse ("modern", "classic", "tkinter", "test")


def browse(kind: str, start: str = "", title: str = "", places: list[str] | None = None) -> str:
    global BUSY, LAST_PICKER
    if BUSY:
        return ""
    BUSY = True
    try:
        hook = os.environ.get("DFR_TEST_PICKER_FILE")
        if hook and kind in ("vault-folder", "case-file"):
            LAST_PICKER = "test"
            return _test_picker(Path(hook), kind, start)
        if kind == "vault-folder" and sys.platform == "win32" and not os.environ.get("DFR_NO_MODERN_PICKER"):
            # NEW-38: the Explorer-style Vista+ folder window (IFileOpenDialog, FOS_PICKFOLDERS) opened in the vault,
            # in-process through ctypes; the classic tree dialog and tkinter are only fallbacks if it can't open.
            import win_picker
            try:
                chosen = win_picker.pick_folder(start, title, places=places or [])
                LAST_PICKER = "modern"
                return chosen
            except win_picker.PickerUnavailable as exc:
                try:
                    print(f"Modern folder picker unavailable ({exc}); using the classic folder dialog.", file=sys.stderr, flush=True)
                except (OSError, ValueError, AttributeError):  # no console in the windowed exe
                    pass
        return _browse(kind, start, title)
    finally:
        BUSY = False


def _test_picker(hook: Path, kind: str, start: str) -> str:
    """NEW-37: automated tests only (DFR_TEST_PICKER_FILE set): instead of opening a dialog, answer with the path in
    that JSON file ({"answer": "<path>" or "" for Cancel}) and record what the dialog was asked to show."""
    data = json.loads(hook.read_text(encoding="utf-8")) if hook.is_file() else {}
    data.setdefault("calls", []).append({"kind": kind, "start": start})
    hook.write_text(json.dumps(data), encoding="utf-8")
    return data.get("answer") or ""


def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _browse(kind: str, start: str = "", title: str = "") -> str:
    global LAST_PICKER
    if sys.platform == "win32":
        if kind == "vault-folder":
            # NEW-37: the classic folder dialog has a "Make New Folder" button and starts in the given folder.
            dialog = ("$d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.ShowNewFolderButton = $true; "
                      f"$d.Description = {_ps_quote(title or 'Choose a folder')}; $d.SelectedPath = {_ps_quote(start)}")
            chosen = "$d.SelectedPath"
            LAST_PICKER = "classic"
        elif kind == "case-file":
            # NEW-142 (1.0.32): the Explorer-style Open window, opened in the given folder, one existing file
            dialog = ("$d = New-Object System.Windows.Forms.OpenFileDialog; $d.CheckFileExists = $true; $d.Multiselect = $false; "
                      f"$d.Title = {_ps_quote(title or 'Choose the file')}; $d.InitialDirectory = {_ps_quote(start)}")
            chosen = "$d.FileName"
            LAST_PICKER = "classic"
        elif kind == "file":
            dialog = "$d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = 'Choose file'"
            chosen = "$d.FileName"
        else:
            dialog = "$d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = 'Choose folder'; $d.ValidateNames = $false; $d.CheckFileExists = $false; $d.CheckPathExists = $true; $d.FileName = 'Select folder'"
            chosen = "$path = $d.FileName; if (Test-Path $path -PathType Container) { $path } else { Split-Path $path }"
        script = f"""
Add-Type -AssemblyName System.Windows.Forms
{dialog}
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.StartPosition = 'CenterScreen'
$owner.ShowInTaskbar = $false
$owner.Opacity = 0
$owner.Show()
$owner.Activate()
if ($d.ShowDialog($owner) -eq 'OK') {{ {chosen} }}
$owner.Close()
"""
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-WindowStyle", "Hidden", "-Command", script],
                capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            result = None
        if result is not None and result.returncode == 0:
            return result.stdout.strip()  # "" = cancelled
        LAST_PICKER = ""
        # PowerShell missing or failed: fall back to the tkinter dialog below
    if sys.platform != "win32" and sys.platform != "darwin" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise ValueError("A folder picker cannot open here (no desktop display). Type the full path into the box instead.")
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        root.lift()
        root.update()
        if kind == "case-file":
            chosen = filedialog.askopenfilename(parent=root, initialdir=start or None, title=title or None)
        elif kind == "file":
            chosen = filedialog.askopenfilename()
        else:  # NEW-37: start in the given folder; the Tk folder dialog has its own New folder button on Windows
            chosen = filedialog.askdirectory(parent=root, initialdir=start or None, title=title or None, mustexist=False if kind == "vault-folder" else True)
        root.destroy()
        LAST_PICKER = "tkinter" if kind == "vault-folder" else LAST_PICKER
        return chosen or ""
    except Exception as exc:
        raise ValueError(f"A folder picker could not open on this computer ({exc.__class__.__name__}). Type the full path into the box instead.") from None


def pick_vault_folder(conn, start: str = "", case_id: int | None = None) -> dict:
    """NEW-37: the case form's Browse button. Opens the native folder picker (with a New folder button) at the vault, or
    at the suggested / current subfolder, and returns the chosen folder relative to the vault ('' = the vault itself).
    Cancelling returns {"cancelled": True}. A folder outside the vault, the vault's _Deleted / .dfr-incoming folders or
    (when editing) a folder inside the case's own folder are refused with a message; nothing is changed either way."""
    root = vault_root(conn)
    root.mkdir(parents=True, exist_ok=True)
    begin = root
    rel = clean_subfolder(start)
    if rel:
        candidate = root.joinpath(*rel.split("/"))
        while candidate != root and not candidate.is_dir():
            candidate = candidate.parent
        begin = candidate if candidate.is_dir() else root
    chosen = browse("vault-folder", start=str(begin), title=f"Choose the folder in the vault ({root}) where the case folder goes", places=[str(root)])
    if not chosen:
        return {"cancelled": True, "picker": LAST_PICKER}
    picked = Path(chosen)
    try:
        real_root, real_pick = os.path.normcase(str(root.resolve())), os.path.normcase(str(picked.resolve()))
        inside_vault = os.path.commonpath([real_root, real_pick]) == real_root
    except (ValueError, OSError):
        inside_vault = False
    if not inside_vault:
        raise ValueError(f"That folder is outside the vault: {picked}. Choose a folder inside {root} (use New folder in the picker to make one).")
    relative = Path(os.path.relpath(picked.resolve(), root.resolve())).as_posix()
    relative = "" if relative in (".", "") else relative
    if not picked.resolve().is_dir():
        raise ValueError(f"That folder does not exist: {picked}.")
    first = relative.split("/")[0] if relative else ""
    if first in ("_Deleted", ".dfr-incoming"):
        raise ValueError(f"The vault's {first} folder can't hold cases. Choose another folder.")
    if relative and clean_subfolder(relative) != relative:
        raise ValueError(f"That folder name can't be used for a case folder ({relative}). Choose or make a folder with a plain name.")
    if case_id:
        row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if row:
            own = case_relative(row).lower()
            if relative and (relative.lower() == own or relative.lower().startswith(own + "/")):
                raise ValueError("A case folder can't be moved into itself. Choose a folder outside this case's folder.")
    return {"subfolder": relative, "picker": LAST_PICKER, "display": "\\".join([vault_display_name(conn)] + ([p for p in relative.split("/")] if relative else []))}


def vault_display_name(conn) -> str:
    return setting(conn, "vault_name", "") or vault_root(conn).name or "Vault"


def _clear_sqlite_sidecars(path: Path):
    for leftover in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        leftover.unlink(missing_ok=True)


def snapshot_database(dest: Path, source: Path | None = None, conn=None) -> int:
    """A consistent, self-contained copy of the case database (SQLite online backup API).

    Uses a new connection when only a path is given, so a backup can run while the desk is
    open without holding the request lock. Returns the number of cases in the snapshot.
    """
    dest = Path(dest)
    _clear_sqlite_sidecars(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    opened = None
    src = conn
    if src is None:
        opened = sqlite3.connect(str(source or DB_PATH), timeout=30)
        src = opened
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
        dst.commit()
        # A self-contained file: no -wal/-shm left next to the snapshot.
        dst.execute("PRAGMA journal_mode=DELETE")
        count = dst.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
    finally:
        dst.close()
        if opened is not None:
            opened.close()
    if conn is not None and count == 0 and conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]:
        raise ValueError("Backup snapshot missed the cases. Try again after restarting the desk.")
    return count


def pack_backup_zip(target: Path, snapshot: Path, cases: int, data_dir: Path | None = None):
    """The Settings > Backup zip layout: data/dfr_manager.db, backup-info.txt, optional paragraphs and logo."""
    folder = Path(data_dir or DATA)
    logo = folder / "agency-logo"
    paragraphs = folder / "paragraphs.json"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(snapshot, "data/dfr_manager.db")
        archive.writestr("data/backup-info.txt", f"cases={cases}\napp_version={APP_VERSION}\nschema_version={upgrade.file_schema_version(snapshot)}\n")
        if paragraphs.is_file():
            archive.write(paragraphs, "data/paragraphs.json")
        if logo.is_file():
            archive.write(logo, "data/agency-logo")


def write_backup(conn) -> Path:
    conn.commit()
    snapshot = DATA / "backup-snapshot.db"
    try:
        count = snapshot_database(snapshot, conn=conn)
        target = export_path("DFR-Manager-backup", ".zip")
        pack_backup_zip(target, snapshot, count)
        return target
    finally:
        _clear_sqlite_sidecars(snapshot)


# NEW-88: automatic background backups in the data folder's Auto Backups subfolder
# (the same zip format as Download backup, so Settings > Backup > Import backup can restore them).
# Default data folder is %LOCALAPPDATA%\DFR Manager; a portable.txt (or an adopted <program>\data
# folder) puts it next to the program, e.g. Desktop\DFR Manager Beta\data\Auto Backups.
AUTO_BACKUP_FOLDER = "Auto Backups"
AUTO_BACKUP_RECENT = 10          # keep the 10 most recent backups
AUTO_BACKUP_DAILY_DAYS = 7       # plus the latest backup from each of the last 7 calendar days
AUTO_BACKUP_INTERVAL = 12 * 60   # seconds; a periodic backup is written only if the data has changed
AUTO_BACKUP_NAME = re.compile(r"^DFR-Manager-backup-\d{8}-\d{6}(?:-\d+)?\.zip$")
_auto_backup_lock = threading.Lock()
_auto_backup_stop = threading.Event()
_auto_backup_thread = None


def auto_backup_dir(data_dir: Path | None = None) -> Path:
    return Path(data_dir or DATA) / AUTO_BACKUP_FOLDER


def _friendly_backup_time(ts: float) -> str:
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%m/%d/%Y ") + dt.strftime("%I:%M %p").lstrip("0")


def list_auto_backups(data_dir: Path | None = None) -> list[dict]:
    folder = auto_backup_dir(data_dir)
    if not folder.is_dir():
        return []
    items = []
    for path in folder.iterdir():
        if not path.is_file() or not AUTO_BACKUP_NAME.match(path.name):
            continue
        st = path.stat()
        items.append({"name": path.name, "size": st.st_size, "mtime": st.st_mtime, "at": _friendly_backup_time(st.st_mtime)})
    items.sort(key=lambda row: (row["mtime"], row["name"]), reverse=True)
    return items


def auto_backup_file(name: str, data_dir: Path | None = None) -> Path:
    folder = auto_backup_dir(data_dir).resolve()
    target = (folder / Path(name).name).resolve()
    if target.parent != folder or not target.is_file() or not AUTO_BACKUP_NAME.match(target.name):
        raise ValueError("That automatic backup was not found.")
    return target


def data_mtime(data_dir: Path | None = None, db_path: Path | None = None) -> float:
    folder = Path(data_dir or DATA)
    db = Path(db_path or (folder / DB_PATH.name if data_dir else DB_PATH))
    latest = 0.0
    for path in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm"), folder / "paragraphs.json", folder / "agency-logo"):
        if path.exists():
            latest = max(latest, path.stat().st_mtime)
    return latest


def latest_auto_backup(data_dir: Path | None = None) -> Path | None:
    rows = list_auto_backups(data_dir)
    if not rows:
        return None
    return auto_backup_dir(data_dir) / rows[0]["name"]


def auto_backup_needed(interval: float | None = None, now: float | None = None,
                       data_dir: Path | None = None, db_path: Path | None = None) -> bool:
    """True when a new automatic backup should be written. interval=None means startup/shutdown
    (skip only when an existing auto backup already covers the current data)."""
    db = Path(db_path or (Path(data_dir) / DB_PATH.name if data_dir else DB_PATH))
    if not db.exists():
        return False
    latest = latest_auto_backup(data_dir)
    source = data_mtime(data_dir, db)
    if latest and source <= latest.stat().st_mtime + 0.001:
        return False
    if interval is not None:
        now = time.time() if now is None else now
        if latest and (now - latest.stat().st_mtime) < interval:
            return False
    return True


def _cleanup_auto_backup_temps(folder: Path, keep: set[Path] | None = None):
    keep = keep or set()
    for path in folder.iterdir():
        if path in keep:
            continue
        if path.name.startswith(".") and path.suffix in {".zip", ".db", ".tmp"} or ".tmp." in path.name:
            if path.name.startswith("."):
                try:
                    path.unlink()
                except OSError:
                    pass


def rotate_auto_backups(data_dir: Path | None = None, recent: int = AUTO_BACKUP_RECENT,
                        daily_days: int = AUTO_BACKUP_DAILY_DAYS, now: datetime | None = None):
    """Keep the `recent` newest zips, plus the latest zip from each of the last `daily_days` calendar days."""
    folder = auto_backup_dir(data_dir)
    if not folder.is_dir():
        return
    now = now or datetime.now()
    files = [p for p in folder.iterdir() if p.is_file() and AUTO_BACKUP_NAME.match(p.name)]
    files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    keep: set[Path] = set(files[:recent])
    by_day: dict[date, Path] = {}
    for path in files:
        day = datetime.fromtimestamp(path.stat().st_mtime).date()
        by_day.setdefault(day, path)  # newest first, so the first seen is that day's latest
    for offset in range(daily_days):
        path = by_day.get((now.date() - timedelta(days=offset)))
        if path is not None:
            keep.add(path)
    for path in files:
        if path not in keep:
            path.unlink(missing_ok=True)
    _cleanup_auto_backup_temps(folder, keep=set())


def write_auto_backup(reason: str = "periodic", source: Path | None = None, conn=None,
                      data_dir: Path | None = None, db_path: Path | None = None) -> Path | None:
    """Write a restorable backup zip into Auto Backups (temp file, then atomic rename)."""
    folder_root = Path(data_dir or DATA)
    db = Path(db_path or source or (folder_root / DB_PATH.name if data_dir else (source or DB_PATH)))
    if not db.exists():
        return None
    with _auto_backup_lock:
        folder = auto_backup_dir(folder_root)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = folder / f"DFR-Manager-backup-{stamp}.zip"
        n = 2
        while target.exists():
            target = folder / f"DFR-Manager-backup-{stamp}-{n}.zip"
            n += 1
        token = secrets.token_hex(4)
        tmp_zip = folder / f".{target.stem}-{token}.tmp.zip"
        tmp_db = folder / f".{target.stem}-{token}.tmp.db"
        try:
            count = snapshot_database(tmp_db, source=db, conn=conn)
            pack_backup_zip(tmp_zip, tmp_db, count, data_dir=folder_root)
            os.replace(tmp_zip, target)  # atomic on the same volume; a crash mid-write leaves the previous zip
        except Exception:
            tmp_zip.unlink(missing_ok=True)
            raise
        finally:
            _clear_sqlite_sidecars(tmp_db)
        rotate_auto_backups(folder_root)
        return target


def startup_auto_backup() -> Path | None:
    """NEW-88: a backup of the previous state, taken before connect() may migrate or change it."""
    if not DB_PATH.exists() or not auto_backup_needed():
        return None
    try:
        return write_auto_backup(reason="startup", source=DB_PATH)
    except Exception:
        print("Automatic backup at startup failed (the desk will still start).")
        return None


def shutdown_auto_backup() -> Path | None:
    """NEW-88: a backup on a clean quit, only if the data has changed since the last auto backup."""
    if not auto_backup_needed():
        return None
    try:
        return write_auto_backup(reason="shutdown")
    except Exception:
        print("Automatic backup at shutdown failed.")
        return None


def start_auto_backup_thread():
    """Background loop: every 12 minutes, write a backup only if the data has changed. Never blocks the UI."""
    global _auto_backup_thread
    _auto_backup_stop.clear()

    def loop():
        while not _auto_backup_stop.wait(AUTO_BACKUP_INTERVAL):
            try:
                if auto_backup_needed(interval=AUTO_BACKUP_INTERVAL):
                    write_auto_backup(reason="periodic")
            except Exception:
                print("Automatic backup failed.")
                traceback.print_exc()

    _auto_backup_thread = threading.Thread(target=loop, name="auto-backup", daemon=True)
    _auto_backup_thread.start()


def stop_auto_backup_thread():
    _auto_backup_stop.set()


REQUIRED_TABLES = {"cases", "evidence", "settings"}
# NEW-35: columns every DFR Manager database has had since the first version (pristine 445678f). A database without
# them is not a DFR Manager database (for example a backup from the older "DFR Bench" program), however its tables are named.
DFR_SIGNATURE = {
    "settings": {"key", "value"},
    "cases": {"case_number", "request_agency", "request_date", "crime", "examiner_role"},
    "evidence": {"case_id", "evidence_number", "year", "seq", "evidence_type"},
}
RESTORE_KEEP = 20
NOT_CHANGED = "Your current data was not changed."


class BackupRefused(ValueError):
    """A backup that cannot be restored. The message is plain English and always ends with NOT_CHANGED."""


def inspect_database(path: Path) -> dict:
    """NEW-35: what a database file is, read-only. kind: dfr | foreign | damaged | empty | newer."""
    info = {"kind": "damaged", "schema": 0, "detail": ""}
    try:
        probe = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        info["detail"] = str(exc)
        return info
    try:
        try:
            if probe.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                info["detail"] = "integrity check failed"
                return info
            tables = {row[0] for row in probe.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        except sqlite3.DatabaseError as exc:
            info["detail"] = str(exc)
            return info
        if not tables:
            info["kind"] = "empty"
            return info
        missing = [f"{table}.{col}" for table, cols in DFR_SIGNATURE.items()
                   for col in sorted(cols - (upgrade.columns(probe, table) if table in tables else set()))]
        if missing:
            info.update(kind="foreign", detail=", ".join(missing[:6]),
                        bench=bool({"contacts", "inquiries", "coc_events"} & tables))
            return info
        info["schema"] = upgrade.current_version(probe)
        info["kind"] = "newer" if info["schema"] > SCHEMA_VERSION else "dfr"
        return info
    finally:
        probe.close()


def _refusal(info: dict, what: str = "This backup") -> str:
    kind = info["kind"]
    if kind == "foreign":
        why = ("is not a DFR Manager backup (it looks like a database from the older DFR Bench program)" if info.get("bench")
               else "is not a DFR Manager backup, or is from an older or unsupported version (its case database does not have the DFR Manager layout),")
        return f"{what} {why} and can't be restored. {NOT_CHANGED}"
    if kind == "empty":
        return f"{what} has an empty database and can't be restored. Download a new backup from the computer that has the cases. {NOT_CHANGED}"
    if kind == "newer":
        return (f"{what} was made by a newer version of DFR Manager (data schema {info['schema']}; this is version {APP_VERSION}, "
                f"schema {SCHEMA_VERSION}) and can't be restored here. Install the newer version first. {NOT_CHANGED}")
    return f"The database in {what.lower() if what != 'This backup' else 'this backup'} is damaged (it does not open or fails its integrity check) and can't be restored. {NOT_CHANGED}"


_reference_columns = None


def reference_schema() -> dict:
    """{table: {column: (type, notnull, default)}} of a brand-new database at the current schema, built in memory."""
    global _reference_columns
    if _reference_columns is None:
        ref = sqlite3.connect(":memory:")
        try:
            ensure_columns(ref)
            _reference_columns = {
                table: {r[1]: (r[2], r[3], r[4]) for r in ref.execute(f'PRAGMA table_info("{table}")')}
                for (table,) in ref.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            _reference_columns["__sql__"] = {name: sql for name, sql in ref.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}
        finally:
            ref.close()
    return _reference_columns


def missing_schema(conn) -> list[str]:
    ref = reference_schema()
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    gaps = []
    for table, cols in ref.items():
        if table == "__sql__":
            continue
        if table not in tables:
            gaps.append(table)
            continue
        have = upgrade.columns(conn, table)
        gaps += [f"{table}.{col}" for col in cols if col not in have]
    return gaps


def repair_schema(conn) -> list[str]:
    """NEW-35: add any table or column a DFR Manager database is missing (nothing is removed or rewritten), so a page
    never fails with 'no such column'. Returns what was added."""
    ref = reference_schema()
    added = []
    for gap in missing_schema(conn):
        if "." not in gap:
            conn.execute(ref["__sql__"][gap].replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
            added.append(gap)
            continue
        table, col = gap.split(".", 1)
        kind, _notnull, default = ref[table][col]
        definition = (kind or "TEXT") + (f" DEFAULT {default}" if default is not None else "")
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{col}" {definition}')
        added.append(gap)
    conn.commit()
    return added


def smoke_test(path: Path):
    """The queries behind Dashboard, Cases, Evidence and a case page, run on a candidate database before it is used."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        [case_dict(row) for row in conn.execute("SELECT * FROM cases ORDER BY request_date DESC, id DESC")]
        [evidence_dict(conn, row) for row in conn.execute("SELECT * FROM evidence ORDER BY year DESC, seq DESC")]
        conn.execute("SELECT * FROM tasks ORDER BY done, id").fetchall()
        conn.execute("SELECT * FROM files ORDER BY id DESC LIMIT 1").fetchall()
        public_settings(conn)
    finally:
        conn.close()


def _stage_database(source: Path, staging: Path, what: str = "This backup") -> Path:
    """Copy a candidate database into the staging folder, check it, bring it to the current schema through the normal
    verified migrations, and prove the main pages work on it. Raises BackupRefused; the live data is never touched."""
    info = inspect_database(source)
    if info["kind"] != "dfr":
        raise BackupRefused(_refusal(info, what))
    staged = staging / DB_PATH.name
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(staged)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    try:
        upgrade.migrate(staged, DESK_MIGRATIONS, APP_VERSION, staging / "backups", protected=PROTECTED_TABLES)
        conn = sqlite3.connect(staged)
        try:
            repair_schema(conn)
            gaps = missing_schema(conn)
            if gaps or conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupRefused(f"{what} could not be brought up to this version (missing: {', '.join(gaps[:5]) or 'integrity'}) and can't be restored. {NOT_CHANGED}")
            conn.execute("PRAGMA journal_mode=DELETE")
        finally:
            conn.close()
        smoke_test(staged)
    except BackupRefused:
        raise
    except Exception as exc:
        raise BackupRefused(f"{what} could not be opened by this version ({exc.__class__.__name__}: {str(exc)[:120]}) and can't be restored. {NOT_CHANGED}") from None
    return staged


def pre_restore_copies() -> list[Path]:
    folder = DATA / "backups"
    if not folder.is_dir():
        return []
    return sorted(folder.glob("dfr_manager-before-restore-*.db"), key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)  # newest first


def _swap_in(staged: Path, extras: dict | None = None, reason: str = "restore") -> Path:
    """Replace the live database with a verified staged one. A verified copy of the current data (and its paragraphs
    and logo) is kept first in backups/; if anything fails after that, the current data is put back."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = DATA / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    safety = folder / f"dfr_manager-before-{reason}-{stamp}.db"
    n = 1
    while safety.exists():
        n += 1
        safety = folder / f"dfr_manager-before-{reason}-{stamp}-{n}.db"
    close_db()
    side = {}
    if DB_PATH.exists():
        keep_copy(DB_PATH, safety.name)
        check = sqlite3.connect(safety)
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupRefused(f"The safety copy of your current data did not verify, so nothing was restored. {NOT_CHANGED}")
        finally:
            check.close()
        shutil.copy2(safety, DATA / "dfr_manager.before-import.db")
        for name, path in (("paragraphs.json", DATA / "paragraphs.json"), ("agency-logo", LOGO_PATH)):
            if path.is_file():
                side[path] = path.read_bytes()
                (folder / f"{safety.stem}-{name}").write_bytes(side[path])
    try:
        for stale in (DB_PATH.with_name(DB_PATH.name + "-wal"), DB_PATH.with_name(DB_PATH.name + "-shm")):
            stale.unlink(missing_ok=True)
        os.replace(staged, DB_PATH)
        for path, data in (extras or {}).items():
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(data)
        connect()
    except Exception:
        close_db()
        if safety.exists():
            upgrade.restore_file(safety, DB_PATH)
        for path in (DATA / "paragraphs.json", LOGO_PATH):
            if path in side:
                path.write_bytes(side[path])
            elif path in (extras or {}):
                path.unlink(missing_ok=True)  # it was not there before
        raise
    for old in pre_restore_copies()[RESTORE_KEEP:]:
        old.unlink(missing_ok=True)
    return safety


def restore_backup(raw: bytes) -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    staging = DATA / f".restore-staging-{secrets.token_hex(4)}"
    staging.mkdir()
    try:
        return _restore_from(raw, staging)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _restore_from(raw: bytes, staging: Path) -> dict:
    """NEW-35: everything is checked in a staging folder first; the live data changes only after the backup passed."""
    temp = staging / "import.zip"
    temp.write_bytes(raw)
    if not zipfile.is_zipfile(temp):
        raise BackupRefused(f"That file is not a DFR Manager backup zip, so it can't be restored. {NOT_CHANGED}")
    try:
        with zipfile.ZipFile(temp) as archive:
            names = [n for n in archive.namelist() if not n.endswith("/")]
            db_name = next((n for n in names if n.rsplit("/", 1)[-1] == "dfr_manager.db"), "")
            if not db_name:
                other = [n.rsplit("/", 1)[-1] for n in names if n.lower().endswith((".db", ".sqlite", ".sqlite3"))]
                if other:
                    raise BackupRefused(f"This backup is not a DFR Manager backup (it holds {other[0]} instead of data/dfr_manager.db, so it comes from an "
                                        f"older or different program) and can't be restored. {NOT_CHANGED}")
                raise BackupRefused(f"That zip has no DFR Manager case database (data/dfr_manager.db), so it can't be restored. {NOT_CHANGED}")
            candidate = staging / "candidate.db"
            candidate.write_bytes(archive.read(db_name))
            extras = {}
            para = next((n for n in names if n.rsplit("/", 1)[-1] == "paragraphs.json"), "")
            if para:
                data = archive.read(para)
                try:
                    if not isinstance(json.loads(data.decode("utf-8")), dict):
                        raise ValueError
                except (ValueError, UnicodeDecodeError):
                    raise BackupRefused(f"The edited report wording (paragraphs.json) in this backup is damaged, so it can't be restored. {NOT_CHANGED}") from None
                extras[DATA / "paragraphs.json"] = data
            logo = next((n for n in names if n.rsplit("/", 1)[-1] == "agency-logo"), "")
            if logo:
                data = archive.read(logo)
                if image_mime(data):
                    extras[LOGO_PATH] = data
    except zipfile.BadZipFile:
        raise BackupRefused(f"That backup zip is damaged, so it can't be restored. {NOT_CHANGED}") from None
    staged = _stage_database(candidate, staging)
    safety = _swap_in(staged, extras)
    return {"pre_restore_backup": safety.name}


def undo_restore(name: str = "") -> dict:
    """NEW-35: put back the data from before a restore (Settings > Backup), through the same checks as a restore."""
    copies = pre_restore_copies()
    chosen = next((p for p in copies if p.name == name), None) if name else None
    if name and not chosen:
        raise BackupRefused(f"That pre-restore copy was not found. {NOT_CHANGED}")
    candidates = [chosen] if chosen else [p for p in copies if inspect_database(p)["kind"] == "dfr"]
    if not candidates:
        raise BackupRefused(f"There is no copy from before a restore to put back. {NOT_CHANGED}")
    DATA.mkdir(parents=True, exist_ok=True)
    staging = DATA / f".restore-staging-{secrets.token_hex(4)}"
    staging.mkdir()
    try:
        staged = _stage_database(candidates[0], staging, "That pre-restore copy")
        extras = {}
        for name_, path in (("paragraphs.json", DATA / "paragraphs.json"), ("agency-logo", LOGO_PATH)):
            side = candidates[0].with_name(f"{candidates[0].stem}-{name_}")
            extras[path] = side.read_bytes() if side.is_file() else None  # absent before the restore: absent again
        safety = _swap_in(staged, extras, reason="undo")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return {"restored_from": candidates[0].name, "pre_undo_backup": safety.name}


RECOVERY_NOTE = ""


def recover_foreign_database():
    """NEW-35: at start, a live database that is not a DFR Manager database (for example an old DFR Bench backup that an
    earlier version restored) is set aside, unchanged, and the newest good copy from before a restore is put back."""
    global RECOVERY_NOTE
    if not DB_PATH.exists() or DB_PATH.stat().st_size == 0:
        return
    info = inspect_database(DB_PATH)
    if info["kind"] != "foreign":
        return
    folder = DATA / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    aside = folder / f"not-a-dfr-manager-database-{datetime.now():%Y%m%d-%H%M%S}.db"
    keep_copy(DB_PATH, aside.name)
    candidates = [p for p in pre_restore_copies() + [DATA / "dfr_manager.before-import.db"] if p.is_file() and inspect_database(p)["kind"] == "dfr"]
    for stale in (DB_PATH.with_name(DB_PATH.name + "-wal"), DB_PATH.with_name(DB_PATH.name + "-shm")):
        stale.unlink(missing_ok=True)
    if candidates:
        upgrade.restore_file(candidates[0], DB_PATH)
        RECOVERY_NOTE = (f"Your data was put back from {candidates[0].name}, the automatic copy made before a backup was restored. "
                         f"The restored backup was not a DFR Manager database; it was kept, unchanged, as backups/{aside.name}.")
    else:
        DB_PATH.unlink()
        RECOVERY_NOTE = (f"The case database was not a DFR Manager database and no copy from before a restore was found, so the desk started empty. "
                         f"The old file was kept, unchanged, as backups/{aside.name}. Restore a DFR Manager backup zip from Settings > Backup.")
    print(RECOVERY_NOTE)


def keep_copy(db: Path, name: str):
    """A consistent copy of a database into data/backups (SQLite backup API, so -wal changes are included)."""
    folder = DATA / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(db)
    dst = sqlite3.connect(folder / name)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")  # NEW-35: a self-contained file (no -wal/-shm appear when it is read)
    finally:
        src.close()
        dst.close()


def export_stats(conn) -> Path:
    """NEW-30: write this desk's stats file for the Supervisor Hub (see dfrstats.py for exactly what is in it)."""
    desk_id = setting(conn, "desk_id", "")
    if not desk_id:
        _m10_desk_id(conn)
        conn.commit()
        desk_id = setting(conn, "desk_id", "")
    examiner = setting(conn, "examiner_name", "")
    doc = dfrstats.build(conn, desk_id, examiner, setting(conn, "agency", ""))
    who = re.sub(r"[^A-Za-z0-9]+", "-", examiner).strip("-") or "desk"
    target = export_path(f"DFR-stats-{who}", ".dfrstats")
    target.write_bytes(dfrstats.dumps(doc))
    return target


def install_update(raw: bytes) -> dict:
    """NEW-30: 'Install update from file'. Verifies the whole package first; replaces program files only (never data)."""
    temp = DATA / "incoming.dfrupdate"
    temp.write_bytes(raw)
    try:
        manifest, files = upgrade.read_update(temp, PACKAGE_IDS, APP_VERSION)
    finally:
        temp.unlink(missing_ok=True)
    frozen = bool(getattr(sys, "frozen", False))
    if manifest.get("kind") != ("exe" if frozen else "source"):
        raise ValueError("That update package is for the " + ("program-folder (Python)" if manifest.get("kind") == "source" else "exe") +
                         " version of DFR Manager, not this one. Nothing was changed.")
    try:
        if frozen:
            exe = Path(sys.executable).resolve()
            new_exe = exe.with_name(exe.stem + ".new.exe")
            new_exe.write_bytes(next(iter(files.values())))
            script = DATA / "apply-update.bat"
            # (no os.getppid() here: it needs PssCaptureSnapshot, which Wine lacks; the swap retries while the exe's launcher exits)
            script.write_text(upgrade.exe_swap_script(exe, new_exe, os.getpid(), subprocess.list2cmdline(sys.argv[1:])), encoding="oem" if os.name == "nt" else "utf-8")  # cmd reads .bat in the OEM code page
            subprocess.Popen(["cmd", "/c", str(script)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True, env=upgrade.child_env())
            stop_process(delay=1.0)
            return {"version": manifest["version"], "restart": "automatic", "message": f"Installing {manifest['version']}. The desk restarts by itself in a few seconds."}
        upgrade.install_files(ROOT, files)
    except PermissionError:
        raise ValueError("The program folder cannot be written (for example under Program Files). Copy the new version over the old one "
                         "as an administrator instead. Your data is not affected.") from None
    return {"version": manifest["version"], "restart": "manual",
            "message": f"Version {manifest['version']} is installed. Quit and start DFR Manager again to finish. Your data was not touched."}


def fpr_rows(conn, evidence_ids: list[int] | None) -> list[dict]:
    query = """
      SELECT e.*, c.case_number, c.request_city, c.request_date, c.crime
      FROM evidence e JOIN cases c ON c.id = e.case_id
    """
    rows = conn.execute(query).fetchall()
    chosen = []
    for row in rows:
        if evidence_ids and row["id"] not in evidence_ids:
            continue
        request = row["request_date"]
        parsed = None
        if request:
            try:
                parsed = datetime.strptime(request[:10], "%Y-%m-%d").date()
            except ValueError:
                parsed = None
        volume, scale = effective_volume(conn, row)
        try:
            volume, scale = clean_volume(volume, scale)
        except ValueError:
            raise ValueError(f"{row['evidence_number']} has a volume that is not a number ({row['volume']}). Fix it on the item and export again.")
        chosen.append({
            "owner": row["owner"] or "",
            "crime": row["crime"] or "",
            "request_date": parsed,
            "type": row["evidence_type"] or "",
            "dfr": row["evidence_number"] or "",
            "volume": float(volume) if volume else None,
            "scale": scale if volume else (row["scale"] or ""),
            "city": row["request_city"] or "",
            "case": row["case_number"] or "",
            "other_type": row["other_type"] or row["device_type"] or "",
        })
    return chosen


def export_fpr(conn, evidence_ids: list[int] | None, template_bytes: bytes) -> Path:
    if not template_bytes:
        raise ValueError("Choose the FPR template file.")
    if not zipfile.is_zipfile(BytesIO(template_bytes)):
        raise ValueError("That file is not an Excel .xlsx workbook. Choose the blank FPR template.")
    template = DATA / "fpr_upload.xlsx"
    template.write_bytes(template_bytes)
    rows = fpr_rows(conn, evidence_ids)
    if not rows:
        raise ValueError("No DFR records matched that selection.")
    groups: dict[tuple, list] = {}
    for row in rows:
        # "Doe, John" and "John Doe" are the same subject.
        last, first = fpr_export.split_name(row["owner"])
        groups.setdefault((row["case"].casefold(), last.casefold(), first.casefold()), []).append(row)
    official = fpr_export.load_case_types(template)
    reports = [fpr_export.build_report(group, official) for group in groups.values()]
    EXPORT_NOTES["fpr"] = [note for report in reports for note in report.get("notes") or []]
    out = export_path("FPR", ".xlsx")
    shutil.copy2(template, out)
    book = openpyxl.load_workbook(out)
    sheet = book["Reports"]
    original_end, last = fpr_export.ensure_capacity(sheet, len(reports))
    for index, report in enumerate(reports):
        fpr_export.write_report_row(sheet, 2 + index, report)
    book.save(out)
    fpr_export.patch_output(out, original_end, last)
    return out


def export_dfr(conn, evidence_ids: list[int] | None) -> Path:
    book = dfr_book(conn, evidence_ids)
    out = export_path("DFR", ".xlsx")
    book.save(out)
    return out


def dfr_row_values(conn, row) -> list:
    """One item's row on a year sheet (the DFR columns since NEW-36)."""
    volume, scale = effective_volume(conn, row)
    try:
        number = float(clean_volume(volume, scale)[0] or "") if volume else None
    except ValueError:
        number = None
    volume = (int(number) if number is not None and number.is_integer() else number) if number is not None else volume
    try:
        requested = datetime.strptime((row["request_date"] or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        requested = row["request_date"]
    return [
        row["evidence_number"], requested, row["case_number"], row["request_city"],
        row["request_agency"], row["request_officer_name"], row["owner"], row["crime"],
        row["make"], row["model"], row["evidence_type"], row["legal"],
        volume, scale, row["icac"], row["password"], row["brute_force"],
    ]


def fill_dfr_summary(conn, summary, rows, per_year: list[tuple[str, int]]):
    """NEW-111 / NEW-112: the Summary sheet: last and next DFR numbers (whole desk), counts of the listed items and the
    number of items on each year sheet (Arial)."""
    from openpyxl.styles import Font
    numbers = dfr_numbers(conn)
    lines = [
        ("DFR Manager evidence list", ""),
        ("", ""),
        ("Last DFR number", numbers["last"] or "None yet"),
        ("Next DFR number", numbers["next"]),
        ("Most recently added", numbers["latest"] or "None yet"),
        ("Evidence items", len(rows)),
        ("Cases", len({row["case_id"] for row in rows})),
        ("Updated", datetime.now().strftime("%m/%d/%Y %H:%M").lstrip("0").replace("/0", "/")),
        ("Examiner", setting(conn, "examiner_name", "")),
        ("Agency", setting(conn, "agency", "")),
        ("", ""),
        ("Items per year", "Items"),
    ] + [(year, count) for year, count in per_year]
    for line in lines:
        summary.append(list(line))
    for cells in summary.iter_rows():
        for cell in cells:
            cell.font = Font(name="Arial", size=11, bold=cell.column == 1)
    summary["A1"].font = Font(name="Arial", size=14, bold=True)
    for ref in ("B3", "B4"):
        summary[ref].font = Font(name="Arial", size=16, bold=True)
    summary["B12"].font = Font(name="Arial", size=11, bold=True)
    summary.column_dimensions["A"].width = 24
    summary.column_dimensions["B"].width = 34


DFR_HEADERS = [
    "DFR", "Request Date", "Case #", "Offense City", "Agency", "Agent", "Owner", "Crime",
    "Make", "Model", "Type", "Legal", "Volume", "Scale", "ICAC",
    "Password", "Brute",
]  # NEW-36: Color, Carrier, OS, Serial and Notes removed
OTHER_YEAR_SHEET = "Other"
_YEAR_RE = r"((?:19|20)\d{2})"


def dfr_year_of(conn, row, fmt: dict | None = None, intake: str = "") -> str:
    """NEW-112 (1.0.26): the year sheet an item goes on. First the year in its DFR number read with the DFR number
    format in Settings (any prefix, with or without the hyphen); then a year in a number made under an earlier format
    (another prefix); a number without a year uses the item's intake date, then the date it was added. 'Other' when
    none gives a year."""
    fmt = fmt or dfr_format(conn)
    number = str(row["evidence_number"] or "").strip()
    with_year = (fmt.get("year") or "Yes") == "Yes"
    if with_year:
        prefix = re.escape((fmt.get("prefix") or "").strip())
        match = re.match(rf"^{prefix}{_YEAR_RE}-?\d{{2,5}}(?!\d)", number, re.I)
        if match:
            return match.group(1)
    match = re.match(rf"^[^\d]*{_YEAR_RE}-?\d{{2,5}}(?!\d)", number)
    if match and (with_year or str(row["year"] or "") == match.group(1)):
        return match.group(1)
    for value in (intake, row["created"]):
        match = re.match(rf"^{_YEAR_RE}-\d{{2}}-\d{{2}}", str(value or "").strip())
        if match:
            return match.group(1)
    return OTHER_YEAR_SHEET


def _dfr_sort_key(number) -> list:
    """Natural order of DFR numbers (DFR2026-009 before DFR2026-010, any prefix)."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.lower()) for part in re.split(r"(\d+)", str(number or "")) if part]


def dfr_book(conn, evidence_ids: list[int] | None):
    """Export DFR's workbook. NEW-112 (1.0.26): a Summary sheet first (last / next DFR number, items per year), then one
    sheet per year of the DFR numbers, newest year first, each with the same columns and sorted by DFR number, then
    'Other' (no year found). NEW-115 (1.0.27): no Extractions sheet. NEW-111's synced evidence list is this same workbook."""
    query = """
      SELECT e.*, c.case_number, c.request_city, c.request_agency, c.request_officer_name,
             c.request_date, c.crime
      FROM evidence e JOIN cases c ON c.id = e.case_id
      ORDER BY e.year, e.seq
    """
    rows = [row for row in conn.execute(query) if not evidence_ids or row["id"] in evidence_ids]
    if evidence_ids and not rows:
        raise ValueError("No DFR records matched that selection.")
    fmt = dfr_format(conn)
    by_year: dict[str, list] = {}
    for row in rows:
        by_year.setdefault(dfr_year_of(conn, row, fmt, first_intake(conn, row["id"])), []).append(row)
    years = sorted((year for year in by_year if year != OTHER_YEAR_SHEET), key=int, reverse=True)
    if OTHER_YEAR_SHEET in by_year:
        years.append(OTHER_YEAR_SHEET)
    book = openpyxl.Workbook()
    summary = book.active
    summary.title = "Summary"
    fill_dfr_summary(conn, summary, rows, [(year, len(by_year[year])) for year in years])
    for year in years or [str(date.today().year)]:  # an empty desk still gets this year's sheet with the column titles
        sheet = book.create_sheet(year)
        sheet.append(DFR_HEADERS)
        for row in sorted(by_year.get(year, []), key=lambda item: (_dfr_sort_key(item["evidence_number"]), item["id"])):
            sheet.append(dfr_row_values(conn, row))
        for cell in sheet["B"][1:]:
            cell.number_format = "m/d/yyyy"
    # NEW-115 (1.0.27): no Extractions sheet (the extractions stay on the desk)
    return book


ANDROID_TAGS = [
    "PY_ANDROID_DEV", "PY_ANDROID_DEBUG", "PY_ANDROID_AWAKE", "PY_ANDROID_TRANSFER",
    "PY_ANDROID_VERIFY", "PY_ANDROID_TIMEOUT", "PY_ANDROID_SOURCES", "PY_ANDROID_LOCKOFF",
    "PY_ANDROID_RECOVERY",
]
APPLE_TAGS = [
    "PY_IOS_DEV", "PY_IOS_SDP", "PY_IOS_TRUST", "PY_IOS_TIMEOUT",
    "PY_IOS_LOWPOWER", "PY_IOS_LOCKOFF", "PY_IOS_RECOVERY", "PY_IOS_DFU",
]


PROCESSING_TOOLS = ("axiom", "examine", "cellebrite", "griffeye", "xways")
REPORT_PROCESSING_NOTE = {"last": ""}


def missing_processing(kind: str, exam: dict, no_extraction: bool, no_exam: bool = False) -> bool:
    """NEW-43: an extracted item (not 'No extraction was possible') has no processing software ticked. The Warrant flow is
    not checked: an SW return without processing has its own paragraph. NEW-134: nor an item with 'No exam conducted'."""
    if no_extraction or no_exam or kind == "warrant":
        return False
    return not any((exam or {}).get(f"proc_{name}") for name in PROCESSING_TOOLS)


def processing_problem(kind: str, exam: dict, no_extraction: bool, no_exam: bool = False) -> str:
    """NEW-55 (1.0.9): Write report needs processing software for every extracted Mobile, Computer and Storage item
    (Mobile Full / Portable, PC Full / Portable) unless 'No extraction was possible' is ticked, so no report is written
    without its processing paragraphs. The Warrant (SW Data) flow is not checked: without processing it writes its
    manual-review paragraph (three_b). Returns the message, or '' when the report can be written.
    NEW-134 (1.0.31): 'No exam conducted' (extracted, then passed to another examiner for processing) needs no
    processing software either; the report is written without processing paragraphs."""
    if no_extraction or no_exam or kind == "warrant":
        return ""
    ticked = [name for name in PROCESSING_TOOLS if (exam or {}).get(f"proc_{name}")]
    if not ticked:
        return ("No processing software is selected in Forensic exam info. Tick the software used (Axiom / Examine, "
                "Cellebrite, Griffeye or X-Ways), or tick 'No extraction was possible' or 'No Exam Conducted', then write the report.")
    # NEW-56 (1.0.10): Mobile Full with only X-Ways is no longer refused; it writes the eight_xways paragraph.
    return ""


def report_file(conn, case, evidence, kind: str, template_name: str, options: dict) -> Path:
    settings = public_settings(conn)
    exam = {}
    try:
        exam = json.loads(evidence["exam_json"] or "{}")
    except json.JSONDecodeError:
        exam = {}
    checks = {}
    try:
        selected = json.loads(evidence["checklist_json"] or "[]")
    except json.JSONDecodeError:
        selected = []
    tags = ANDROID_TAGS if evidence["checklist_platform"] == "android" else APPLE_TAGS if evidence["checklist_platform"] == "apple" else []
    for index, tag in enumerate(tags):
        checks[tag] = index in selected or str(index) in selected
    acquisition = conn.execute(
        "SELECT * FROM acquisitions WHERE evidence_id = ? ORDER BY id DESC LIMIT 1",
        (evidence["id"],),
    ).fetchone()
    shaped_case = {
        "case_number": case["case_number"],
        "examiner_role": case["examiner_role"],
        "examiner": case["examiner"],
        "agency": case["request_agency"],
        "badge": case["request_officer_title"],
        "requester": case["request_officer_name"],
        "crime": case["crime"],
        "opened_on": case["request_date"],
        "owner": evidence["owner"],
        "suspect_name": case["suspect_name"] if "suspect_name" in case.keys() else "",  # NEW-72: SW Data report name
    }
    drives = [dict(row) for row in conn.execute("SELECT * FROM drives WHERE evidence_id = ? ORDER BY id", (evidence["id"],))]
    drive = drives[0] if drives else {}
    shaped_evidence = {
        "evidence_number": evidence["evidence_number"],
        "owner": evidence["owner"],
        "brand": evidence["make"],
        "model": evidence["model"],
        "unique_id": evidence["serial"],
        "legal": evidence["legal"],
        "airplane": evidence["airplane_mode"],
        "evidence_type": evidence["evidence_type"],
        "device_type": evidence["device_type"],
        "time_frame": evidence["warrant_limited"],
        "tf_start": evidence["warrant_start"],
        "tf_end": evidence["warrant_end"],
        "provider": evidence["provider"],
        "account_owner": evidence["owner"],  # NEW-37: the Owner is the account owner
        "account_id": evidence["account_identifier"],
        "size_text": evidence["volume"] or drive.get("volume") or "",
        "size_scale": evidence["scale"] or drive.get("scale") or "",
        "carrier": evidence["carrier"],
        "os_version": evidence["os_version"],
        "color": evidence["color"],
        "phone_number": evidence["phone_number"],
        "imei": evidence["imei"],
        "display_name": evidence["display_name"],
        "iccid": evidence["iccid"],
        "password": evidence["password"],
        "hd_make": drive.get("make") or "",
        # NEW-109 (1.0.24): with no drive row, the imaged media is the extraction's source media (from the imaging log)
        "hd_model": drive.get("model") or (dict(acquisition).get("media_model") if acquisition else "") or "",
        "hd_serial": drive.get("serial") or (dict(acquisition).get("media_serial") if acquisition else "") or "",
        "warrant_served": evidence["warrant_served"] if "warrant_served" in evidence.keys() else "",
        "data_returned": evidence["data_returned"] if "data_returned" in evidence.keys() else "",
        # NEW-36 report fields
        "agency_number": evidence["agency_number"] or "",
        "intake_date": effective_intake(conn, case, evidence)[0],  # NEW-45: Case Agent SW Data -> Data returned date
        "intake_from_person": first_intake_officer(conn, evidence["id"]),  # NEW-136: From side of this item's Intake record
        "memory_card": evidence["memory_card"] or "",
        "sim_card": evidence["sim_card"] or "",
        "condition": evidence["device_condition"] or "",
        "cvip": cvip_state(conn, case["id"]),
    }
    shaped_acq = dict(acquisition) if acquisition else {}
    versions = exam.get("versions") or {}
    report_options = {
        # The acquisition tool comes from the extraction record only. exam["software"]
        # lists the processing tools and must not replace it.
        "acquisition_tool": shaped_acq.get("software") or "",
        "acquisition_version": shaped_acq.get("software_version") or "",
        "cellebrite_version": versions.get("cellebrite") or "",
        "griffeye_version": versions.get("griffeye") or "",
        "xways_version": versions.get("xways") or "",
        "examine_version": versions.get("axiom") or "",
        "checks": checks,
        "sw_date": evidence["warrant_served"] if "warrant_served" in evidence.keys() and evidence["warrant_served"] else (evidence["warrant_start"] or case["request_date"]),
        "return_date": evidence["data_returned"] if "data_returned" in evidence.keys() else "",
        "image_date": shaped_acq.get("acquire_date") or "",
        "provider": evidence["provider"],
        "artifacts": exam.get("artifacts") or [],
        "artifact_sources": exam.get("artifact_sources") or {},
        # NEW-80: a combined tag ('Videos - AD/CE') saved before 1.0.15 under one sub-tag counts for each kind it names
        "artifact_tags": expand_media_tags(exam.get("artifact_tags") or {}),
        "artifact_counts": exam.get("artifact_counts") or {},
        # NEW-76: the Cellebrite report's ticked artifact types, their counts and tags
        "cellebrite_artifacts": exam.get("cellebrite_artifacts") or [],
        "cellebrite_counts": exam.get("cellebrite_counts") or {},
        "cellebrite_tags": exam.get("cellebrite_tags") or {},
        # NEW-51: the Pictures / Videos sub-tag ticks are saved from 1.0.8 on; older exams use the AXIOM tag map.
        "media_subtags_saved": bool(exam.get("media_subtags_saved")),
    }
    report_options["notes"] = evidence["notes"] or ""
    # NEW-68: every extraction of the item (date order); the report writes a tool paragraph for each and the
    # IMAGE ACQUISITION LOG lists them all. The latest one entered stays "the" extraction for the single-value fields.
    every = [dict(row) for row in extraction_list(conn, evidence["id"])]
    report_options["extractions"] = [{key: row.get(key) or "" for key in ("acquire_date", "software", "software_version", "extraction_type", "volume", "scale")}
                                     for row in every]
    acquire_rows = every if len(every) > 1 else ([shaped_acq] if shaped_acq else [])  # NEW-139: filled once the template is known
    report_options["no_extraction"] = bool(options.get("no_extraction"))
    report_options["no_evidence"] = bool(options.get("no_evidence"))
    report_options["no_exam"] = bool(options.get("no_exam")) if "no_exam" in options else bool(evidence["no_exam"])  # NEW-134
    # NEW-51: the old program asked "Were additional extractions performed?" (five / six_cellebrite_multiple).
    report_options["multiple_extractions"] = bool(options.get("multiple_extractions"))
    for name in ("axiom", "cellebrite", "griffeye", "examine", "xways"):
        if exam.get(f"proc_{name}"):
            report_options[f"proc_{name}"] = True
    # NEW-55 (1.0.9): required, not only a warning (NEW-43 let the report be written anyway).
    problem = processing_problem(kind, exam, report_options["no_extraction"], report_options["no_exam"])
    if problem:
        raise ValueError(problem)
    REPORT_PROCESSING_NOTE["last"] = ""
    if kind.startswith("mobile") and evidence["evidence_type"] == "Etech" and not shaped_evidence["condition"]:
        # NEW-36: the condition is optional when saving the item, but the Mobile DFR needs it (the dialog asks).
        chosen_condition = options.get("condition") or ""
        if not chosen_condition:
            raise ValueError("Choose the device condition (Good, Scratched / Cracked, Severely Cracked or Not Working) before writing the Mobile DFR.")
        check_choice("Device condition", chosen_condition, CONDITIONS)
        conn.execute("UPDATE evidence SET device_condition = ?, updated = ? WHERE id = ?", (chosen_condition, now(), evidence["id"]))
        shaped_evidence["condition"] = chosen_condition
    folder = templates_folder(conn)
    template = folder / Path(template_name or suggested_template(kind, list_templates(folder), recent_templates(conn))).name
    # NEW-58: the Device photos chosen in Write report (PY_PHOTO1..4); boxes without a photo print blank.
    photo_paths, photo_ids = report_photo_choice(conn, evidence, options.get("photos"), template if template.is_file() else Path())
    report_options["photo_paths"] = photo_paths
    # NEW-139 (1.0.32): IMAGE ACQUISITION LOG: each extraction's linked imaging log, read now from its Original /
    # Working copy folder (never stored); a broken link stops the write (LogLinkBroken: the page offers to reconnect it,
    # use the summary for it, or cancel). A template without the field never reads a log.
    wants_log = "PY_ACQUIRE" in template_tags(template) if template.is_file() else kind.startswith("pc")
    logs = linked_logs(acquire_rows, options.get("log_summary_ids")) if wants_log else {}
    report_options["acquire_note"] = "\n\n".join(text for text in (acquisition_log(row, logs) for row in acquire_rows) if text)
    payload, filename = write_report(template, kind, shaped_case, shaped_evidence, shaped_acq, report_options, {
        "examiner_title": settings["examiner_title"],
        "examiner": settings["examiner_name"],
        "agency": settings["agency"],
    })
    REPORT_WARNINGS["last"] = list(report_warnings())
    if REPORT_PROCESSING_NOTE["last"]:
        REPORT_WARNINGS["last"].append(REPORT_PROCESSING_NOTE["last"])  # NEW-43
    from report_engine import OFFICIAL, outdated_template
    if outdated_template(template):
        REPORT_WARNINGS["last"].insert(0, f"{template.name} is an older copy of the official template and is missing the newer fields. Use Settings > Templates > Update official templates.")
    # NEW-45: only when the template has an Intake Date box; Case Agent SW Data needs no Intake entry (Data returned is used).
    if not shaped_evidence["intake_date"] and "PY_INTAKEDATE" in template_tags(template):
        if case_agent_sw_data(case, evidence):
            REPORT_WARNINGS["last"].append("The Data returned date of this SW Data item is blank, so the Intake Date box is blank.")
        else:
            REPORT_WARNINGS["last"].append("This item has no Intake entry in its chain of custody, so the Intake Date box is blank.")
    official = OFFICIAL.get(kind, "")
    from report_engine import template_matches
    if not template_name and official and template.name != official and not template_matches(template.name, kind):
        REPORT_WARNINGS["last"].insert(0, f"{official} is not in the Templates folder, so {template.name} was used instead.")
    chosen = re.sub(r'[<>:"/\\|?*]', "", options.get("filename") or "").strip()
    if chosen:
        filename = chosen if chosen.lower().endswith(".docx") else chosen + ".docx"
    target, custom = report_target(conn, case, evidence, filename, options)  # NEW-61
    if not custom and target.exists() and not options.get("overwrite"):
        raise FileExistsError(f"{target.name} already exists in this item's Reports folder. Replace it?")
    try:
        target.write_bytes(payload)
    except OSError as exc:
        if not custom:
            raise
        raise ReportFolderUnavailable(f"DFR Manager could not save {target.name} in the report folder {target.parent} ({exc.strerror or exc}).", str(target.parent)) from None
    record_file(conn, case["id"], evidence["id"], target, "report")
    if photo_ids is not None:  # NEW-58: rewriting the report offers the same photos in the same boxes
        set_setting(conn, report_photos_key(evidence["id"]), json.dumps(photo_ids))
    return target


def custody_report(conn, case, ids: list[int], save_copy: bool, copy_from: str = "", filename: str = "", overwrite: bool = False):
    """Chain of custody PDF for the chosen items of a case (all items when none are chosen).

    Returns the download copy in data/ and, when asked, the copy saved to the case's Reports folder.
    NEW-85: copy_from reuses an already-generated export (the print preview) so Print/Save writes
    the exact PDF that was shown, without building a second one.
    NEW-133 (1.0.31): filename is the name the examiner typed for the saved copy (made safe for Windows, .pdf added);
    an existing file is never replaced silently: FileExistsError (409) unless overwrite was confirmed.
    """
    build_custody_pdf = custody_pdf_builder()
    rows = conn.execute("SELECT * FROM evidence WHERE case_id = ? ORDER BY year, seq", (case["id"],)).fetchall()
    if not rows:
        raise ValueError("This case has no evidence items.")
    if ids:
        known = {row["id"] for row in rows}
        missing = [str(item) for item in ids if item not in known]
        if missing:
            raise NotFound(f"Evidence item {', '.join(missing)} is not on this case.")
        rows = [row for row in rows if row["id"] in set(ids)]
    items = [evidence_dict(conn, row) for row in rows]
    for item in items:  # NEW-125: edited / removed custody records print with their original values and the reason
        item["custody_corrections"] = custody_audit_rows(conn, evidence_id=item["id"])
    total = conn.execute("SELECT COUNT(*) FROM evidence WHERE case_id = ?", (case["id"],)).fetchone()[0]
    if copy_from:
        source = download_target(copy_from)
        if not source.is_file():
            raise NotFound("The previewed custody PDF is no longer available. Close the preview and try again.")
        payload = source.read_bytes()
        target = source
    else:
        payload = build_custody_pdf(
            setting(conn, "agency", ""), dict(case), items, total,
            examiner=setting(conn, "examiner_name", ""), font_dir=FONTS,
        )
        tag = re.sub(r"[^A-Za-z0-9\-]+", "-", case["case_number"]).strip("-") or "case"
        target = export_path(f"Custody-{tag}", ".pdf")
        target.write_bytes(payload)
    saved = None
    if save_copy:
        reports = custody_forms_folder(conn, case)  # NEW-123: Documents/Custody Forms (listed on the Files tab)
        typed = custody_copy_name(filename)
        if typed:
            saved = inside(reports, reports / typed)
            if saved.exists() and not overwrite:
                raise FileExistsError(f"{typed} already exists in the case's Custody Forms folder. Replace it?")
        else:
            saved = unique_target(reports, custody_default_name(case, len(items), total))
        saved.write_bytes(payload)
        record_file(conn, case["id"], None, saved, "custody")
    return target, saved


def custody_default_name(case, count: int, total: int) -> str:
    """The suggested name of a saved chain of custody report (NEW-123; NEW-133 shows it in the editable box)."""
    scope = "All items" if count == total else f"{count} items"
    return safe_name(f"Chain of Custody - {case['case_number']} - {scope} - {datetime.now():%Y-%m-%d}.pdf", 150)


WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}


def custody_copy_name(filename: str) -> str:
    """NEW-133: a typed file name made safe for Windows: no folder parts, no characters Windows refuses, no trailing dots
    or spaces, not a reserved device name, at most 150 characters, ending in .pdf. '' when nothing usable was typed."""
    text = str(filename or "").replace("\\", "/").split("/")[-1].strip()
    if text.lower().endswith(".pdf"):
        text = text[:-4]
    text = re.sub(r'[<>:"|?*\x00-\x1f]', "", text)
    text = " ".join(text.split()).strip(" .")
    if not text:
        return ""
    if text.split(".")[0].upper() in WINDOWS_RESERVED:
        text = "_" + text
    return text[:146].rstrip(" .") + ".pdf"


def custody_transaction(conn, payload: dict):
    """NEW-110: (case, transaction, items) for a saved transaction (custody_id or txn_id: every entry logged with it)
    or for the unsaved entry in the custody dialog (draft: evidence_ids, action, at, from / to name and agency)."""
    draft = payload.get("draft")
    if isinstance(draft, dict):
        ids = id_list(draft.get("evidence_ids") or [])
        if not ids:
            raise ValueError("Select at least one evidence item.")
        transaction = {key: str(draft.get(key) or "").strip() for key in ("action", "from_person", "from_agency", "to_person", "to_agency")}
        transaction["action"] = transaction["action"] or "Transfer"
        raw_date = str(draft.get("at") or "").strip()
        transaction["at"] = parse_date(raw_date) if raw_date else today()
        if raw_date and not transaction["at"]:
            raise ValueError("Enter the date as M/D/YYYY.")
        notes = {evidence_id: str(draft.get("notes") or "").strip() for evidence_id in ids}  # NEW-122
    else:
        txn_id = str(payload.get("txn_id") or "").strip()
        if not txn_id:
            row = conn.execute("SELECT * FROM custody WHERE id = ?", (int(payload.get("custody_id") or 0),)).fetchone()
            if not row:
                raise NotFound("That custody record was not found.")
            txn_id = row["txn_id"] or ""
            entries = [row] if not txn_id else conn.execute("SELECT * FROM custody WHERE txn_id = ? ORDER BY id", (txn_id,)).fetchall()
        else:
            entries = conn.execute("SELECT * FROM custody WHERE txn_id = ? ORDER BY id", (txn_id,)).fetchall()
        if not entries:
            raise NotFound("That custody transaction was not found.")
        first = entries[0]
        transaction = {key: first[key] or "" for key in ("action", "at", "from_person", "from_agency", "to_person", "to_agency")}
        transaction["txn_id"] = txn_id
        ids = [entry["evidence_id"] for entry in entries]
        notes = {entry["evidence_id"]: str(entry["notes"] or "").strip() for entry in entries}  # NEW-122: each entry's note
    rows = [conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence_id,)).fetchone() for evidence_id in ids]
    if any(row is None for row in rows):
        raise NotFound("An evidence item of this transaction was not found.")
    if len({row["case_id"] for row in rows}) != 1:
        raise ValueError("A custody transaction's items must all be on one case.")
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (rows[0]["case_id"],)).fetchone()
    rows.sort(key=lambda row: (row["year"] or 0, row["seq"] or 0, row["id"]))
    return case, transaction, [dict(dict(row), custody_note=notes.get(row["id"], "")) for row in rows]


def custody_transaction_report(conn, payload: dict):
    """NEW-110: the approved single-transaction form as a PDF (download copy in data/); save_copy also puts it in the
    case's Reports folder. copy_from reuses the previewed PDF, as the cumulative report does (NEW-85)."""
    build = transaction_pdf_builder()
    case, transaction, items = custody_transaction(conn, payload)
    copy_from = str(payload.get("copy_from") or "")
    if copy_from:
        target = download_target(copy_from)
        if not target.is_file():
            raise NotFound("The previewed custody form is no longer available. Close the preview and try again.")
        data = target.read_bytes()
    else:
        data = build(setting(conn, "agency", ""), dict(case), transaction, items, font_dir=FONTS)
        tag = re.sub(r"[^A-Za-z0-9\-]+", "-", case["case_number"]).strip("-") or "case"
        target = export_path(f"Custody-Transaction-{tag}", ".pdf")
        target.write_bytes(data)
    saved = None
    if payload.get("save_copy"):
        if isinstance(payload.get("draft"), dict):  # NEW-124: only a recorded transaction's form is kept as a file
            raise ValueError("Save the custody entry first; then its form can be saved as a PDF.")
        reports = custody_forms_folder(conn, case)  # NEW-123 / NEW-124: Documents/Custody Forms
        when = str(transaction.get("at") or "")[:10] or f"{datetime.now():%Y-%m-%d}"
        saved = unique_target(reports, safe_name(f"Custody Transaction - {case['case_number']} - {transaction.get('action') or 'Transfer'} - {when}.pdf", 150))
        saved.write_bytes(data)
        record_file(conn, case["id"], None, saved, "custody")
    return target, saved


# ---------------- NEW-123..128 (1.0.29) ----------------
CUSTODY_FORMS = "Custody Forms"  # NEW-123 / NEW-124: case folder / Documents / Custody Forms


def custody_forms_folder(conn, case) -> Path:
    base = case_folder(conn, case)
    folder = inside(base, base / DOCS / CUSTODY_FORMS)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


CUSTODY_PICTURES = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".gif", ".bmp", ".webp", ".heic")
CUSTODY_UPLOAD_TYPES = (".pdf",) + CUSTODY_PICTURES  # NEW-128: scanned / photographed signed forms
CUSTODY_UPLOAD_REFUSED = "Only PDF files and pictures (JPG, PNG, TIFF, GIF, BMP, WEBP, HEIC) can be added to Custody Forms."


def is_custody_forms_folder(conn, case, folder: Path) -> bool:
    """NEW-128: True when folder is this case's Documents/Custody Forms folder (Windows compares names without case)."""
    wanted = case_path(conn, case) / DOCS / CUSTODY_FORMS
    try:
        return str(Path(folder).resolve()).casefold() == str(wanted.resolve()).casefold()
    except OSError:
        return False


def picture_pdf(path: Path) -> bytes:
    """NEW-128: a one-page PDF of a scanned / photographed custody form, so it can go into the Print bundle."""
    from PIL import Image, ImageOps
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        dpi = img.info.get("dpi") or (200, 200)
        resolution = float(dpi[0] or 200) if isinstance(dpi, (tuple, list)) else float(dpi or 200)
        if img.width / max(resolution, 1) > 17 or img.height / max(resolution, 1) > 22:  # no 40-inch pages
            resolution = max(img.width / 8.5, img.height / 11.0)
        out = BytesIO()
        img.convert("RGB").save(out, "PDF", resolution=max(resolution, 72.0))
        return out.getvalue()


def sync_custody_forms(conn, case) -> int:
    """NEW-123: PDFs in the case's Documents/Custody Forms folder (saved there by DFR Manager, or put there by hand) are
    listed on the Files tab: any not in the files table yet are recorded as custody forms. Nothing is moved or removed."""
    folder = case_path(conn, case) / DOCS / CUSTODY_FORMS
    if not folder.is_dir():
        return 0
    known = {os.path.normcase(str(row["path"] or "")) for row in conn.execute("SELECT path FROM files")}
    added = 0
    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_file() and entry.suffix.lower() in CUSTODY_UPLOAD_TYPES and os.path.normcase(str(entry)) not in known:
            record_file(conn, case["id"], None, entry, "custody")
            added += 1
    return added


# ---- NEW-125: custody records added by mistake can be corrected or removed; the original is always kept ----
CUSTODY_EDIT_FIELDS = ("action", "at", "from_person", "from_agency", "to_person", "to_agency", "notes")
CUSTODY_LABELS = {"action": "Action", "at": "Date", "from_person": "From name", "from_agency": "From agency", "to_person": "To name",
                  "to_agency": "To agency", "notes": "Notes"}
CUSTODY_ACTIONS = ("Intake", "Transfer", "Release", "Return")


def custody_snapshot(row) -> dict:
    keys = row.keys()
    return {key: (row[key] if key in keys else "") or "" for key in ("id", "evidence_id", "txn_id", *CUSTODY_EDIT_FIELDS, "created")}


def custody_edit_counts(conn, evidence_id: int) -> dict:
    try:
        return {row[0]: row[1] for row in conn.execute(
            "SELECT custody_id, COUNT(*) FROM custody_audit WHERE evidence_id = ? AND op = 'edit' GROUP BY custody_id", (evidence_id,))}
    except sqlite3.OperationalError:  # a database not migrated yet
        return {}


def custody_audit_rows(conn, case_id: int | None = None, evidence_id: int | None = None) -> list[dict]:
    where, args = ("evidence_id = ?", (evidence_id,)) if evidence_id is not None else ("case_id = ?", (case_id,))
    try:
        rows = conn.execute(f"SELECT * FROM custody_audit WHERE {where} AND op IN ('edit', 'remove') ORDER BY id", args).fetchall()  # NEW-129: form-file deletions are listed apart
    except sqlite3.OperationalError:
        return []
    out = []
    for row in rows:
        item = dict(row)
        item["before"] = json.loads(row["before_json"] or "{}")
        item["after"] = json.loads(row["after_json"]) if row["after_json"] else None
        item["changes"] = [{"field": key, "label": CUSTODY_LABELS[key], "from": item["before"].get(key, ""), "to": item["after"].get(key, "")}
                           for key in CUSTODY_EDIT_FIELDS if item["after"] is not None and item["before"].get(key, "") != item["after"].get(key, "")]
        out.append(item)
    return out


def write_custody_log(lines: list[dict]) -> None:
    """NEW-125: custody-audit.log beside the other logs (one JSON line per corrected or removed record)."""
    if not lines:
        return
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "custody-audit.log", "a", encoding="utf-8") as log:
            for line in lines:
                log.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _custody_audit(conn, op: str, row, reason: str, after: dict | None, stamp: str) -> dict:
    evidence = conn.execute("SELECT e.evidence_number, e.case_id, c.case_number FROM evidence e JOIN cases c ON c.id = e.case_id WHERE e.id = ?",
                            (row["evidence_id"],)).fetchone()
    before = custody_snapshot(row)
    conn.execute(
        "INSERT INTO custody_audit(at, op, custody_id, txn_id, evidence_id, case_id, evidence_number, reason, before_json, after_json, app_version) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (stamp, op, row["id"], row["txn_id"] or "", row["evidence_id"], evidence["case_id"] if evidence else None,
         evidence["evidence_number"] if evidence else "", reason, json.dumps(before, ensure_ascii=False),
         json.dumps(after, ensure_ascii=False) if after is not None else "", APP_VERSION))
    return {"at": stamp, "op": op, "case": evidence["case_number"] if evidence else "", "item": evidence["evidence_number"] if evidence else "",
            "custody_id": row["id"], "txn_id": row["txn_id"] or "", "reason": reason, "before": before, "after": after}


def _custody_reason(payload: dict) -> str:
    reason = " ".join(str(payload.get("reason") or "").split())
    if len(reason) < 3:
        raise ValueError("Enter the reason for the correction (it is kept with the original record).")
    return reason[:500]


def custody_scope(conn, custody_id: int, scope: str) -> list:
    row = conn.execute("SELECT * FROM custody WHERE id = ?", (custody_id,)).fetchone()
    if not row:
        raise NotFound("That custody record was not found.")
    if scope == "transaction" and row["txn_id"]:
        return conn.execute("SELECT * FROM custody WHERE txn_id = ? ORDER BY id", (row["txn_id"],)).fetchall()
    return [row]


def edit_custody(conn, custody_id: int, payload: dict) -> list[dict]:
    """NEW-125: correct a custody record (scope 'transaction': every item logged with it, the default; 'entry': this
    item's record only). The reason is required; the original values are kept in custody_audit and custody-audit.log."""
    reason = _custody_reason(payload)
    rows = custody_scope(conn, custody_id, str(payload.get("scope") or "transaction"))
    wanted = {}
    for key in CUSTODY_EDIT_FIELDS:
        if key in payload:
            value = str(payload.get(key) or "").strip()
            if key == "at":
                value = parse_date(value) if value else ""
                if not value:
                    raise ValueError("Enter the date as M/D/YYYY.")
            if key == "action":
                if value not in CUSTODY_ACTIONS:
                    raise ValueError("Choose the action (Intake, Transfer, Release or Return).")
            wanted[key] = value
    stamp = now()
    lines = []
    for row in rows:
        before = custody_snapshot(row)
        after = dict(before, **wanted)
        if all(str(before[key]) == str(after[key]) for key in CUSTODY_EDIT_FIELDS):
            continue
        conn.execute(f"UPDATE custody SET {', '.join(f'{key} = ?' for key in CUSTODY_EDIT_FIELDS)} WHERE id = ?",
                     (*[after[key] for key in CUSTODY_EDIT_FIELDS], row["id"]))
        lines.append(_custody_audit(conn, "edit", row, reason, {key: after[key] for key in ("id", "evidence_id", "txn_id", *CUSTODY_EDIT_FIELDS, "created")}, stamp))
    if not lines:
        raise ValueError("Nothing was changed.")
    return lines


def remove_custody(conn, payload: dict) -> list[dict]:
    """NEW-125: remove custody records added by mistake. Needs confirm=true and a reason; every removed record is kept
    in custody_audit (all its values) and custody-audit.log, and is listed under the item's custody corrections."""
    if payload.get("confirm") is not True:
        raise ValueError("Confirm the removal: tick that these custody records were added by mistake.")
    reason = _custody_reason(payload)
    ids = id_list(payload.get("custody_ids") or [])
    if not ids:
        raise ValueError("Select at least one custody record to remove.")
    rows = []
    for custody_id in ids:
        row = conn.execute("SELECT * FROM custody WHERE id = ?", (custody_id,)).fetchone()
        if not row:
            raise NotFound(f"Custody record {custody_id} was not found. Nothing was removed.")
        rows.append(row)
    cases = {conn.execute("SELECT case_id FROM evidence WHERE id = ?", (row["evidence_id"],)).fetchone()[0] for row in rows}
    if len(cases) != 1:
        raise ValueError("Custody records of one case can be removed together.")
    stamp = now()
    lines = [_custody_audit(conn, "remove", row, reason, None, stamp) for row in rows]
    conn.executemany("DELETE FROM custody WHERE id = ?", [(row["id"],) for row in rows])
    return lines


# ---- NEW-126: the Files tab opens a file in the default program (only files inside the case folder) ----
def delete_custody_form(conn, row) -> dict:
    """NEW-129: delete one custody form FILE listed on the Files tab (a generated chain of custody report, a saved
    transaction form, an uploaded scan, an older copy in Reports). Only that file, only inside the case folder (the
    stored path is resolved first, so '..' or an outside path is refused). The custody records are not touched (NEW-125
    corrects those). Each deletion is kept: path, size, SHA-256, time and app version in custody_audit (op
    'form-delete') and as a JSON line in custody-audit.log."""
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
    if not case:
        raise NotFound("That file is not on a case.")
    target = stored_path(conn, row["path"] or "")
    try:
        real, base = target.resolve(), case_path(conn, case).resolve()
        within = bool(str(row["path"] or "").strip()) and real.is_relative_to(base) and real != base
    except (OSError, ValueError):
        within = False
    if not within:
        raise OutsideCase(f"{row['filename']} is not inside this case's folder, so DFR Manager does not delete it.")
    size = sha = None
    if real.is_file():
        size, sha = real.stat().st_size, file_sha256(real)
        thumbs.forget(real, thumb_dir())
        real.unlink()
    stamp = now()
    before = {"file_id": row["id"], "filename": row["filename"], "path": str(real), "size": size, "sha256": sha or "",
              "kind": row["kind"], "listed_since": row["uploaded"], "already_missing": size is None}
    conn.execute(
        "INSERT INTO custody_audit(at, op, custody_id, txn_id, evidence_id, case_id, evidence_number, reason, before_json, after_json, app_version) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (stamp, "form-delete", None, "", None, case["id"], "", "Custody form file deleted on the Files tab", json.dumps(before, ensure_ascii=False), "", APP_VERSION))
    conn.execute("DELETE FROM files WHERE id = ?", (row["id"],))
    line = {"at": stamp, "op": "form-delete", "case": case["case_number"], **before, "app_version": APP_VERSION}
    write_custody_log([line])
    return line


# ---- NEW-142 (1.0.32): a Files tab entry whose file is gone from the disk (renamed / moved in Explorer) ----
def _file_record(conn, table: str, record_id: int):
    name = "files" if table == "files" else "legal_docs"
    row = conn.execute(f"SELECT * FROM {name} WHERE id = ?", (record_id,)).fetchone()
    if not row:
        raise NotFound("That file was not found.")
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
    if not case:
        raise OutsideCase("That file is not on a case.")
    return name, row, case


def relocate_start(conn, table: str, record_id: int) -> Path:
    """The Relocate picker opens in the case folder of the listed file."""
    _name, _row, case = _file_record(conn, table, record_id)
    folder = case_path(conn, case)
    return folder if folder.is_dir() else vault_root(conn)


def _audit_file_link(conn, case, op: str, reason: str, before: dict, after: dict | None) -> dict:
    stamp = now()
    conn.execute(
        "INSERT INTO custody_audit(at, op, custody_id, txn_id, evidence_id, case_id, evidence_number, reason, before_json, after_json, app_version) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (stamp, op, None, "", None, case["id"], "", reason, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False) if after is not None else "", APP_VERSION))
    line = {"at": stamp, "op": op, "case": case["case_number"], **before, **({"new_path": after["path"], "new_filename": after["filename"]} if after else {}), "app_version": APP_VERSION}
    write_custody_log([line])
    return line


def relink_case_file(conn, table: str, record_id: int, action: str, payload: dict) -> dict:
    """NEW-142: a file listed on the Files tab that is no longer on the disk.
    relocate: the examiner picks the file now (it must be inside this case's folder); the record's stored path, file name
      and size are rewritten (nothing on the disk is touched). A file already listed under another record is refused.
    unlist ('Remove From List'): removes only the database record, and only while the file is really missing; the disk is
      never touched. A Files-tab record is deleted; a Legal Docs record keeps its other details and only loses the file
      link (the record stays on the Legal Docs tab). Both are kept in custody_audit (ops 'file-relocate' / 'file-unlist')
      and custody-audit.log, like the NEW-129 deletions."""
    name, row, case = _file_record(conn, table, record_id)
    old_path = str(row["path"] or "")
    current = stored_path(conn, old_path)
    before = {"record": "legal" if name == "legal_docs" else "file", "record_id": row["id"], "filename": row["filename"] or "", "path": old_path,
              "size": row["size"], "kind": (row["kind"] if "kind" in row.keys() else row["record_type"]) or ""}
    if old_path.strip() and current.is_file():
        raise ValueError(f"{row['filename']} is on the disk again, so there is nothing to " + ("relocate." if action == "relocate" else "remove from the list."))
    if action == "unlist":
        if name == "legal_docs":
            conn.execute("UPDATE legal_docs SET filename = '', path = '', size = 0, updated = ? WHERE id = ?", (now(), row["id"]))
        else:
            conn.execute("DELETE FROM files WHERE id = ?", (row["id"],))
        line = _audit_file_link(conn, case, "file-unlist", "Missing file removed from the Files tab list (the disk was not touched)", before, None)
        return {"ok": True, "removed": row["filename"], "record": before["record"], "kept_record": name == "legal_docs", "logged": line["at"]}
    chosen = clean_location(payload.get("path"))
    if not chosen:
        raise ValueError("Choose the file.")
    target = Path(chosen)
    try:
        real, base = target.resolve(), case_path(conn, case).resolve()
        within = real.is_relative_to(base) and real != base
    except (OSError, ValueError):
        within = False
    if not within:
        raise OutsideCase(f"{target.name} is not inside this case's folder. Choose the file where it is now, inside the case folder (or move it there first).")
    if not real.is_file():
        raise ValueError(f"{target.name} is not a file that can be read. Choose the file where it is now.")
    stored = vault_relative(conn, real) if name == "legal_docs" else str(target)
    other = conn.execute("SELECT id, filename FROM files WHERE path IN (?, ?) AND NOT (? = 'files' AND id = ?)", (str(target), str(real), name, row["id"])).fetchone()
    if other is None and name == "legal_docs":
        other = conn.execute("SELECT id, filename FROM legal_docs WHERE path = ? AND id != ?", (stored, row["id"])).fetchone()
    if other is not None:
        raise ValueError(f"{real.name} is already listed on the Files tab, so it can't be linked a second time. Remove the missing entry from the list instead.")
    size = real.stat().st_size
    thumbs.forget(current, thumb_dir()) if old_path.strip() else None
    if name == "legal_docs":
        conn.execute("UPDATE legal_docs SET filename = ?, path = ?, size = ?, updated = ? WHERE id = ?", (real.name, stored, size, now(), row["id"]))
    else:
        conn.execute("UPDATE files SET filename = ?, path = ?, size = ? WHERE id = ?", (real.name, stored, size, row["id"]))
    line = _audit_file_link(conn, case, "file-relocate", "Missing file relinked on the Files tab", before, {"filename": real.name, "path": stored, "size": size})
    return {"ok": True, "filename": real.name, "path": stored, "size": size, "record": before["record"], "logged": line["at"]}


def case_file_target(conn, case, raw_path: str) -> Path:
    if not str(raw_path or "").strip():
        raise NotFound("That file has no path.")
    target = stored_path(conn, raw_path)
    folder = case_path(conn, case)
    try:
        real, base = target.resolve(), folder.resolve()
        within = real.is_relative_to(base) and real != base
    except (OSError, ValueError):
        within = False
    if not within:
        raise OutsideCase(f"{target.name} is not inside this case's folder, so it is not opened from here. Use Download or Show in Explorer.")
    if not real.is_file():
        raise NotFound(f"{target.name} is no longer in the case folder (moved or deleted outside DFR Manager).")
    return real


def open_in_viewer(target: Path) -> None:
    """Open a file in the program Windows uses for it (os.startfile), like a double-click in Explorer."""
    hook = os.environ.get("DFR_TEST_OPEN_LOG")
    if hook:  # automated tests only: record what would have been opened
        with open(hook, "a", encoding="utf-8") as log:
            log.write(json.dumps({"path": str(target), "viewer": True}) + "\n")
        return
    if sys.platform == "win32":
        os.startfile(str(target))  # noqa: S606 - a file in the case folder (case_file_target) or a desk export
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


# ---- NEW-127: the case header's Print: chosen documents, in the chosen order, printed or exported as one PDF ----
def item_pdf_builder():
    try:
        from item_pdf import build_item_pdf
    except ImportError as exc:
        raise MissingPackage(REPORTLAB_MISSING) from exc
    return build_item_pdf


def _pdf_beside(path: Path) -> Path | None:
    """A Word report's PDF copy saved next to it with the same name (Word > Save as PDF), if there is one."""
    for candidate in (path.with_suffix(".pdf"), path.with_suffix(".PDF")):
        if candidate.is_file():
            return candidate
    return None


DOCX_NOT_INCLUDED = ("Word document: DFR Manager cannot turn a .docx into a PDF without Microsoft Word, so it is not included. "
                     "Open it in Word, Save as PDF in the same folder with the same name, and it can be included.")


def case_printables(conn, case) -> dict:
    """NEW-127: what the Print dialog offers for a case, in groups. Each entry has a key the bundle endpoint accepts;
    entries that cannot be included (a Word-only report, a missing file) say why."""
    rows = conn.execute("SELECT * FROM evidence WHERE case_id = ? ORDER BY year, seq", (case["id"],)).fetchall()
    from item_text import device_description as _describe
    items = [{"key": f"item:{row['id']}", "group": "Evidence item details", "label": f"{row['evidence_number']} · {_describe(dict(row))}", "ok": True}
             for row in rows]
    reports = []
    for row in conn.execute("SELECT * FROM files WHERE case_id = ? AND kind = 'report' ORDER BY id", (case["id"],)):
        path = Path(row["path"] or "")
        entry = {"key": f"file:{row['id']}", "group": "DFR reports", "label": row["filename"], "ok": True, "note": ""}
        if not path.is_file():
            entry.update(ok=False, note="Missing: the file is no longer in its folder.")
        elif path.suffix.lower() == ".pdf":
            pass
        elif path.suffix.lower() == ".docx" and _pdf_beside(path):
            entry["note"] = f"Included from its PDF copy, {_pdf_beside(path).name}."
        else:
            entry.update(ok=False, note=DOCX_NOT_INCLUDED if path.suffix.lower() in (".docx", ".doc") else "Only PDF files can be included.")
        reports.append(entry)
    custody = []
    if rows and any(conn.execute("SELECT 1 FROM custody WHERE evidence_id = ?", (row["id"],)).fetchone() for row in rows):
        custody.append({"key": "custody:all", "group": "Custody forms", "label": "Chain of custody report (all items)", "ok": True})
    seen = set()
    ids = [row["id"] for row in rows]
    entries = conn.execute(f"SELECT c.*, e.evidence_number FROM custody c JOIN evidence e ON e.id = c.evidence_id WHERE c.evidence_id IN ({','.join('?' * len(ids))}) "
                           "ORDER BY COALESCE(c.at, ''), c.created, c.id", ids).fetchall() if ids else []
    for entry in entries:
        group_key = entry["txn_id"] or f"c{entry['id']}"
        if group_key in seen:
            continue
        seen.add(group_key)
        members = [e for e in entries if (e["txn_id"] or f"c{e['id']}") == group_key]
        who = " → ".join(part for part in (entry["from_person"] or entry["from_agency"] or "", entry["to_person"] or entry["to_agency"] or "") if part)
        numbers = ", ".join(e["evidence_number"] for e in members)
        custody.append({"key": f"txn:{entry['txn_id']}" if entry["txn_id"] else f"entry:{entry['id']}", "group": "Custody forms",
                        "label": f"Custody transaction · {mdy(entry['at'] or '')} {entry['action'] or 'Transfer'}{' · ' + who if who else ''} · {numbers}", "ok": True})
    for row in conn.execute("SELECT * FROM files WHERE case_id = ? AND kind = 'custody' ORDER BY id", (case["id"],)):
        path = Path(row["path"] or "")
        ok = path.is_file() and path.suffix.lower() in CUSTODY_UPLOAD_TYPES  # NEW-128: scanned pictures are printed as a page
        custody.append({"key": f"file:{row['id']}", "group": "Custody forms", "label": f"Saved: {row['filename']}", "ok": ok,
                        "note": "" if ok else ("Missing: the file is no longer in its folder." if not path.is_file() else CUSTODY_UPLOAD_REFUSED)})
    documents = case_document_printables(conn, case)  # NEW-132
    return {"groups": [{"name": "Evidence item details", "entries": items}, {"name": "DFR reports", "entries": reports},
                       {"name": "Custody forms", "entries": custody}, {"name": "Case documents", "entries": documents}]}


PRINT_DOC_TYPES = (".pdf",) + CUSTODY_PICTURES  # NEW-132: PDFs, and pictures printed as a page each
PRINT_SCAN_LIMIT = 5000  # NEW-132: at most this many files are looked at in a case folder


def _print_key_path(path: Path) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(path))


def _picture_note(path: Path) -> str:
    if path.suffix.lower() in report_photos.HEIC_EXTS and not report_photos.heic_supported():
        return report_photos.heic_message(path.name)
    return ""


def case_document_printables(conn, case) -> list:
    """NEW-132 (1.0.31): the Print dialog's 'Case documents': the PDFs (and pictures) uploaded on the Files tab, the
    legal documents, then any other PDF / picture in the case folder that no other group lists (a file appears once:
    files already offered as reports or custody forms, a Word report's PDF copy and item photos are left out)."""
    entries = []
    listed = set()
    for row in conn.execute("SELECT * FROM files WHERE case_id = ?", (case["id"],)):
        listed.add(_print_key_path(stored_path(conn, row["path"] or "")))
        if row["kind"] == "report":
            beside = _pdf_beside(stored_path(conn, row["path"] or ""))
            if beside:
                listed.add(_print_key_path(beside))
    for row in conn.execute("SELECT * FROM files WHERE case_id = ? AND kind = 'file' ORDER BY id", (case["id"],)):
        path = stored_path(conn, row["path"] or "")
        if path.suffix.lower() not in PRINT_DOC_TYPES:
            continue
        note = "Missing: the file is no longer in its folder." if not path.is_file() else _picture_note(path)
        entries.append({"key": f"file:{row['id']}", "group": "Case documents", "label": f"{row['filename']} (case file)", "ok": not note, "note": note})
    for row in conn.execute("SELECT * FROM legal_docs WHERE case_id = ? ORDER BY id", (case["id"],)):
        if not row["path"]:
            continue
        path = stored_path(conn, row["path"])
        listed.add(_print_key_path(path))
        if path.suffix.lower() not in PRINT_DOC_TYPES:
            continue
        note = "Missing: the file is no longer in its folder." if not path.is_file() else _picture_note(path)
        name = row["filename"] or path.name
        entries.append({"key": f"legal:{row['id']}", "group": "Case documents", "label": f"{name} ({row['record_type'] or 'Legal document'})", "ok": not note, "note": note})
    base = case_path(conn, case)
    if base.is_dir():
        seen = 0
        found = []
        for root, dirs, names in os.walk(base):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(names, key=str.lower):
                seen += 1
                if seen > PRINT_SCAN_LIMIT:
                    break
                path = Path(root) / name
                if path.suffix.lower() != ".pdf" or name.startswith("~$") or _print_key_path(path) in listed:
                    continue
                found.append(path)
            if seen > PRINT_SCAN_LIMIT:
                break
        for path in found:
            relative = path.relative_to(base).as_posix()
            entries.append({"key": f"path:{relative}", "group": "Case documents", "label": f"{path.name} (case folder: {path.parent.relative_to(base).as_posix() or '.'})", "ok": True, "note": ""})
    return entries


def printable_pdf(conn, case, key: str) -> tuple[str, bytes]:
    """NEW-127: (label, PDF bytes) for one Print dialog entry of this case."""
    kind, _, ref = str(key or "").partition(":")
    agency, examiner = setting(conn, "agency", ""), setting(conn, "examiner_name", "")
    if kind == "item":
        row = conn.execute("SELECT * FROM evidence WHERE id = ? AND case_id = ?", (int(ref or 0), case["id"])).fetchone()
        if not row:
            raise NotFound("An evidence item in the list is no longer on this case. Reload and try again.")
        return f"{row['evidence_number']} item details", item_pdf_builder()(agency, dict(case), evidence_dict(conn, row), examiner=examiner, font_dir=FONTS)
    if kind == "custody" and ref == "all":
        rows = conn.execute("SELECT * FROM evidence WHERE case_id = ? ORDER BY year, seq", (case["id"],)).fetchall()
        items = [evidence_dict(conn, row) for row in rows]
        for item in items:
            item["custody_corrections"] = custody_audit_rows(conn, evidence_id=item["id"])
        return "Chain of custody report", custody_pdf_builder()(agency, dict(case), items, len(items), examiner=examiner, font_dir=FONTS)
    if kind in ("txn", "entry"):
        request = {"txn_id": ref} if kind == "txn" else {"custody_id": int(ref or 0)}
        tcase, transaction, items = custody_transaction(conn, request)
        if tcase["id"] != case["id"]:
            raise NotFound("That custody transaction is not on this case.")
        return f"Custody transaction {mdy(transaction.get('at') or '')}", transaction_pdf_builder()(agency, dict(tcase), transaction, items, font_dir=FONTS)
    if kind == "legal":  # NEW-132: a legal document (PDF, or a picture printed as a page)
        row = conn.execute("SELECT * FROM legal_docs WHERE id = ? AND case_id = ?", (int(ref or 0), case["id"])).fetchone()
        if not row or not row["path"]:
            raise NotFound("A legal document in the list is no longer on this case. Reload and try again.")
        path = stored_path(conn, row["path"])
        name = row["filename"] or path.name
        if not path.is_file():
            raise NotFound(f"{name} is no longer in its folder.")
        if path.suffix.lower() in CUSTODY_PICTURES:
            return name, picture_pdf(path)
        if path.suffix.lower() != ".pdf":
            raise ValueError(f"{name}: only PDF files and pictures can be included.")
        return name, path.read_bytes()
    if kind == "path":  # NEW-132: another PDF in the case folder (never outside it)
        base = case_path(conn, case).resolve()
        try:
            path = (base / ref).resolve()
        except OSError:
            raise NotFound("That file is not in the case folder.") from None
        if not path.is_relative_to(base) or path.suffix.lower() != ".pdf" or not path.is_file():
            raise NotFound("That file is not a PDF in this case's folder. Reload and try again.")
        return path.name, path.read_bytes()
    if kind == "file":
        row = conn.execute("SELECT * FROM files WHERE id = ? AND case_id = ?", (int(ref or 0), case["id"])).fetchone()
        if not row:
            raise NotFound("A file in the list is no longer on this case. Reload and try again.")
        path = stored_path(conn, row["path"] or "")
        if path.suffix.lower() == ".docx" and _pdf_beside(path):
            path = _pdf_beside(path)
        if not path.is_file():
            raise NotFound(f"{row['filename']} is no longer in its folder.")
        if row["kind"] in ("custody", "file") and path.suffix.lower() in CUSTODY_PICTURES:
            return row["filename"], picture_pdf(path)  # NEW-128; NEW-132: case file pictures too
        if path.suffix.lower() != ".pdf":
            raise ValueError(f"{row['filename']}: {DOCX_NOT_INCLUDED}")
        return row["filename"], path.read_bytes()
    raise NotFound("That document is not available for printing.")


def merge_pdfs(parts: list[tuple[str, bytes]]) -> tuple[bytes, int]:
    """NEW-127: one PDF from the parts, in order, with a bookmark per document (pypdf, bundled in the exe)."""
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    for label, data in parts:
        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                reader.decrypt("")
            start = len(writer.pages)
            for page in reader.pages:
                writer.add_page(page)
        except Exception as exc:
            raise ValueError(f"{label} could not be added to the combined PDF ({exc.__class__.__name__}). It may be damaged or password protected.") from None
        try:
            writer.add_outline_item(title=label, page_number=start)
        except Exception:
            pass
    out = BytesIO()
    writer.write(out)
    return out.getvalue(), len(writer.pages)


def print_bundle(conn, case, payload: dict) -> dict:
    keys = [str(key) for key in (payload.get("keys") or []) if str(key or "").strip()]
    if not keys:
        raise ValueError("Tick at least one document.")
    if len(keys) > 200:
        raise ValueError("Choose at most 200 documents at a time.")
    parts = [printable_pdf(conn, case, key) for key in keys]
    data, pages = merge_pdfs(parts)
    tag = re.sub(r"[^A-Za-z0-9\-]+", "-", case["case_number"]).strip("-") or "case"
    mode = str(payload.get("mode") or "print")
    if mode != "export":
        target = export_path(f"Print-{tag}", ".pdf")
        target.write_bytes(data)
        return {"filename": target.name, "download": f"/api/download?name={target.name}", "pages": pages, "documents": len(parts)}
    folder_text = str(payload.get("folder") or "").strip()
    folder = Path(folder_text) if folder_text else case_folder(conn, case) / DOCS
    if not folder.is_absolute():
        raise ValueError("Choose the folder to save the PDF in.")
    if not folder_text:
        folder.mkdir(parents=True, exist_ok=True)
    if not folder.is_dir():
        raise ValueError(f"That folder does not exist: {folder}.")
    name = safe_name(str(payload.get("filename") or "").strip() or f"{case['case_number']} - Case documents - {datetime.now():%Y-%m-%d}", 150)
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    target = folder / name
    if target.exists() and not payload.get("overwrite"):
        raise FileExistsError(f"{name} already exists in {folder}. Replace it?")
    target.write_bytes(data)
    listed = False
    try:
        if target.resolve().is_relative_to(case_path(conn, case).resolve()):
            record_file(conn, case["id"], None, target, "file")  # saved in the case folder: listed on the Files tab
            listed = True
    except (OSError, ValueError):
        pass
    return {"saved": str(target), "folder": str(folder), "pages": pages, "documents": len(parts), "listed": listed}


# ---------------- NEW-111 (1.0.25): the evidence list kept as an Excel file in a folder of the user's choosing ----------------
SYNC_DEFAULT_NAME = "DFR Evidence List.xlsx"


def sync_file_name(raw) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(raw or "")).strip().strip(".") or SYNC_DEFAULT_NAME
    if not name.lower().endswith(".xlsx"):
        name += ".xlsx"
    return name[:120]


def sync_info(conn) -> dict:
    return {
        "sync_enabled": setting(conn, "sync_enabled", "") == "1",
        "sync_folder": setting(conn, "sync_folder", ""),
        "sync_name": setting(conn, "sync_name", "") or SYNC_DEFAULT_NAME,
        "sync_last_at": setting(conn, "sync_last_at", ""),
        "sync_last_path": setting(conn, "sync_last_path", ""),
        "sync_error": setting(conn, "sync_error", ""),
        "sync_error_at": setting(conn, "sync_error_at", ""),
    }


def save_sync_settings(conn, payload: dict):
    """Turn the synced list on / off, its folder and file name. Turning it on needs a folder that exists."""
    folder = str(payload.get("folder", setting(conn, "sync_folder", "")) or "").strip().strip('"')
    enabled = bool(payload.get("enabled", setting(conn, "sync_enabled", "") == "1"))
    if folder:
        folder = str(Path(folder).expanduser())
    if enabled and not folder:
        raise ValueError("Choose the folder the evidence list is kept in (for example a OneDrive or Google Drive folder).")
    if enabled and not Path(folder).is_dir():
        raise ValueError(f"The folder {folder} does not exist (or its drive is not connected). Choose another folder.")
    set_setting(conn, "sync_folder", folder)
    set_setting(conn, "sync_name", sync_file_name(payload.get("name", setting(conn, "sync_name", ""))))
    set_setting(conn, "sync_enabled", "1" if enabled else "")


def dfr_numbers(conn) -> dict:
    """The highest DFR number used, the one added last and the next one a new item gets (this year's)."""
    highest = conn.execute("SELECT evidence_number FROM evidence ORDER BY year DESC, seq DESC, id DESC LIMIT 1").fetchone()
    latest = conn.execute("SELECT evidence_number FROM evidence ORDER BY id DESC LIMIT 1").fetchone()
    _, upcoming = next_dfr(conn, date.today().year, setting(conn, "initials", ""))
    return {"last": highest[0] if highest else "", "latest": latest[0] if latest else "", "next": upcoming}


def synced_list_book(conn):
    """NEW-111: the synced evidence list is the Export DFR workbook of every item (NEW-112: Summary with the last /
    next DFR number and items per year, then a sheet per year and Other; NEW-115: no Extractions), opened on the Summary."""
    book = dfr_book(conn, None)
    book.active = 0
    return book


def write_synced_list(conn, reason: str = "") -> dict:
    """Write the synced evidence list now (temp file in the same folder, then replace). Never raises: a missing folder
    or a file held open (for example in Excel) is recorded and shown in Settings, and closing is never blocked."""
    info = sync_info(conn)
    folder = Path(info["sync_folder"]) if info["sync_folder"] else None
    error, target = "", None
    try:
        if folder is None:
            raise ValueError("No folder is chosen for the evidence list.")
        if not folder.is_dir():
            raise ValueError(f"The folder {folder} was not found (or its drive is not connected).")
        target = folder / sync_file_name(info["sync_name"])
        temp = folder / f".{target.stem}.{os.getpid()}.tmp.xlsx"
        try:
            synced_list_book(conn).save(temp)
            for attempt in range(3):
                try:
                    os.replace(temp, target)
                    break
                except PermissionError:
                    if attempt == 2:
                        raise ValueError(f"{target.name} could not be replaced: it is open in another program (for example Excel). "
                                         "Close it there; the list is written again the next time the desk closes, or click Update now.") from None
                    time.sleep(0.3)
        finally:
            temp.unlink(missing_ok=True)
    except ValueError as exc:
        error = str(exc)
    except Exception as exc:  # disk full, no permission, ...
        error = f"The evidence list could not be written to {folder}: {getattr(exc, 'strerror', None) or exc}"
    try:
        if error:
            print(f"Synced evidence list ({reason or 'update'}) failed: {error}")
            set_setting(conn, "sync_error", error)
            set_setting(conn, "sync_error_at", now())
        else:
            set_setting(conn, "sync_last_at", now())
            set_setting(conn, "sync_last_path", str(target))
            set_setting(conn, "sync_error", "")
            set_setting(conn, "sync_error_at", "")
        conn.commit()
    except sqlite3.Error:
        pass
    return {"ok": not error, "error": error, "path": str(target) if target and not error else ""}


def shutdown_synced_list():
    """NEW-111: on every way the desk closes (Quit, window closed, page closed / idle), keep the synced list current."""
    try:
        if _db is None:
            return None
        if setting(_db, "sync_enabled", "") != "1":
            return None
        return write_synced_list(_db, reason="closing")
    except Exception:
        print("The synced evidence list could not be updated while closing.")
        return None


def dfr_status(conn, year: int | None = None) -> dict:
    """NEW-114 (1.0.27): for the top of the Evidence page: the next DFR number Add evidence gives (this year) and the
    unused numbers skipped in the year's sequence (below the highest one used). Read live, so it follows add, delete
    and renumber."""
    year = int(year or date.today().year)
    fmt = dfr_format(conn)
    used = {row["seq"] for row in conn.execute("SELECT seq FROM evidence WHERE year = ? AND seq > 0", (year,))}
    numbers = {str(row["evidence_number"]).lower() for row in conn.execute("SELECT evidence_number FROM evidence")}
    _, upcoming = next_dfr(conn, year, setting(conn, "initials", ""))
    top = max(used) if used else 0
    skipped = [format_dfr(conn, year, seq, fmt) for seq in range(1, top) if seq not in used]
    skipped = [number for number in skipped if number.lower() not in numbers]
    return {"year": year, "next": upcoming, "skipped": skipped, "highest": format_dfr(conn, year, top, fmt) if top else "", "used": len(used)}


# ---------------- NEW-116 (1.0.27): Export / Import items (.dfritems) ----------------
# See docs/dfritems-format.md. A zip holding items.json (format "dfr-items", format_version 1) and README.txt.
ITEMS_FORMAT = "dfr-items"
ITEMS_FORMAT_VERSION = 1
ITEMS_FILE = "items.json"
ITEMS_SUFFIX = ".dfritems"
# fields that only mean something on the desk that wrote them (row ids, numbering parts, folders, paths on that computer)
ITEM_SKIP = {"id", "case_id", "year", "seq", "folder", "original_path", "working_path", "updated"}
CASE_SKIP = {"id", "folder", "case_template_id", "officer_contact_id", "updated"}
CHILD_SKIP = {"id", "evidence_id", "original_path", "working_path"}
IMPORT_CHOICES = ("import", "skip", "merge", "renumber")


def _plain(row, skip) -> dict:
    return {key: row[key] for key in row.keys() if key not in skip and (row[key] is None or isinstance(row[key], (str, int, float)))}


def export_items(conn, evidence_ids) -> Path:
    """Write the chosen items, their cases, drives, extractions and the custody entries of those items (grouped by
    transaction) to one .dfritems file. Photos and other files are not carried in format version 1 ('attachments' is
    reserved for them)."""
    ids = id_list(evidence_ids or [])
    if not ids:
        raise ValueError("Select at least one evidence item to export.")
    rows = [conn.execute("SELECT * FROM evidence WHERE id = ?", (eid,)).fetchone() for eid in ids]
    if any(row is None for row in rows):
        raise NotFound("An evidence item to export was not found.")
    rows.sort(key=lambda row: (_dfr_sort_key(row["evidence_number"]), row["id"]))
    cases, items, txns = {}, [], {}
    for row in rows:
        case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
        cases.setdefault(case["case_number"], _plain(case, CASE_SKIP))
        item = _plain(row, ITEM_SKIP)
        item["case_number"] = case["case_number"]
        item["drives"] = [_plain(d, CHILD_SKIP) for d in conn.execute("SELECT * FROM drives WHERE evidence_id = ? ORDER BY id", (row["id"],))]
        item["acquisitions"] = [_plain(a, CHILD_SKIP) for a in conn.execute("SELECT * FROM acquisitions WHERE evidence_id = ? ORDER BY id", (row["id"],))]
        items.append(item)
        for entry in conn.execute("SELECT * FROM custody WHERE evidence_id = ? ORDER BY COALESCE(at, ''), created, id", (row["id"],)):
            key = entry["txn_id"] or f"c{entry['id']}"
            txn = txns.setdefault(key, {"txn": key, **{k: entry[k] or "" for k in ("action", "at", "from_person", "from_agency", "to_person", "to_agency", "notes", "created")}, "items": []})
            txn["items"].append(row["evidence_number"])
    manifest = {
        "format": ITEMS_FORMAT, "format_version": ITEMS_FORMAT_VERSION,
        "source": {"app": APP_NAME, "version": APP_VERSION, "id": setting(conn, "desk_id", "") or "", "examiner": setting(conn, "examiner_name", ""),
                   "agency": setting(conn, "agency", ""), "dfr_format": dfr_format(conn)},
        "exported": now(), "cases": list(cases.values()), "items": items,
        "custody": sorted(txns.values(), key=lambda t: (t["at"], t["created"])), "attachments": [],
    }
    target = export_path("DFR-Items", ITEMS_SUFFIX)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(ITEMS_FILE, json.dumps(manifest, indent=1, ensure_ascii=False))
        archive.writestr("README.txt", "DFR Manager items file (format dfr-items, version 1).\r\n"
                                       "Import it in DFR Manager: Evidence > Export/Import > Import items.\r\n"
                                       "items.json: source, exported, cases[], items[] (each with drives[] and acquisitions[]),\r\n"
                                       "custody[] (one entry per transaction, listing the DFR numbers of its items) and\r\n"
                                       "attachments[] (reserved; photos and files are not carried in version 1).\r\n")
    return target


def read_items_file(path: Path) -> dict:
    """Read and check a .dfritems file. Only cases[].case_number, items[].evidence_number + case_number and the custody
    fields are needed, so a lighter program (cases, evidence and custody only) can write the same file."""
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.getinfo(ITEMS_FILE).file_size > 200 * 1024 * 1024:
                raise ValueError("The items file is too large.")
            data = json.loads(archive.read(ITEMS_FILE).decode("utf-8"))
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, json.JSONDecodeError, OSError):
        raise ValueError("This is not a DFR Manager items file (.dfritems).") from None
    if not isinstance(data, dict) or data.get("format") != ITEMS_FORMAT:
        raise ValueError("This is not a DFR Manager items file (.dfritems).")
    version = data.get("format_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ValueError("The items file has no valid format version.")
    if version > ITEMS_FORMAT_VERSION:
        raise ValueError(f"This items file was made by a newer version (format {version}). Update DFR Manager, then import it.")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("The items file has no evidence items.")
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not str(item.get("evidence_number") or "").strip() or not str(item.get("case_number") or "").strip():
            raise ValueError("Every item in the file needs a DFR number and a case number.")
        key = str(item["evidence_number"]).strip().lower()
        if key in seen:
            raise ValueError(f"The DFR number {item['evidence_number']} is in the file twice.")
        seen.add(key)
    for key in ("cases", "custody", "attachments"):
        if not isinstance(data.get(key) or [], list):
            raise ValueError(f"The items file's '{key}' is not a list.")
    return data


def _existing_item(conn, number: str):
    return conn.execute("SELECT e.*, c.case_number FROM evidence e JOIN cases c ON c.id = e.case_id WHERE e.evidence_number = ? COLLATE NOCASE",
                        (number.strip(),)).fetchone()


def _describe(item) -> str:
    get = item.get if isinstance(item, dict) else (lambda k: item[k] if k in item.keys() else "")
    device = " ".join(str(get(k) or "") for k in ("make", "model")).strip()
    return " · ".join(str(part) for part in (get("evidence_type"), device, get("owner")) if part)


def items_import_preview(conn, path: Path, filename: str = "") -> dict:
    """NEW-116: what importing the file would do, before anything is changed. The file is kept under DATA/imports for
    the apply step."""
    data = read_items_file(path)
    token = secrets.token_hex(8)
    folder = DATA / "imports"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, folder / f"{token}{ITEMS_SUFFIX}")
    case_rows = {str(c.get("case_number") or "").strip().lower() for c in data.get("cases") or [] if isinstance(c, dict)}
    numbers = sorted({str(item["case_number"]).strip() for item in data["items"]}, key=str.lower)
    cases = [{"case_number": number, "exists": bool(conn.execute("SELECT 1 FROM cases WHERE case_number = ? COLLATE NOCASE", (number,)).fetchone()),
              "details": number.lower() in case_rows} for number in numbers]
    custody_count = {}
    for txn in data.get("custody") or []:
        for number in (txn.get("items") or []) if isinstance(txn, dict) else []:
            custody_count[str(number).strip().lower()] = custody_count.get(str(number).strip().lower(), 0) + 1
    items = []
    for item in data["items"]:
        number = str(item["evidence_number"]).strip()
        existing = _existing_item(conn, number)
        items.append({"evidence_number": number, "case_number": str(item["case_number"]).strip(), "description": _describe(item),
                      "custody": custody_count.get(number.lower(), 0), "conflict": bool(existing),
                      "existing": f"{existing['evidence_number']} (case {existing['case_number']}): {_describe(existing)}" if existing else "",
                      "default": "skip" if existing else "import"})
    source = data.get("source") if isinstance(data.get("source"), dict) else {}
    return {"token": token, "file": filename, "source": {k: str(source.get(k) or "") for k in ("app", "version", "examiner", "agency")},
            "exported": str(data.get("exported") or ""), "format_version": data["format_version"], "cases": cases, "items": items,
            "attachments": len(data.get("attachments") or [])}


def _number_parts(conn, number: str, fallback_year: int) -> tuple[int, int]:
    """The year and sequence number of an imported DFR number (kept as it was given on the other desk)."""
    year_text = dfr_year_of(conn, {"evidence_number": number, "year": fallback_year, "created": ""})
    year = int(year_text) if year_text.isdigit() else fallback_year
    rest = number.split(year_text, 1)[1] if year_text.isdigit() and year_text in number else number
    digits = re.findall(r"\d+", rest)
    return year, int(digits[0]) if digits else 0


def _insert_children(conn, table: str, evidence_id: int, rows):
    columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")} - CHILD_SKIP
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        values = {k: v for k, v in row.items() if k in columns and (v is None or isinstance(v, (str, int, float)))}
        keys = ["evidence_id", *values]
        conn.execute(f"INSERT INTO {table}({', '.join(keys)}) VALUES({', '.join('?' for _ in keys)})", (evidence_id, *values.values()))


def items_import_apply(conn, token: str, choices: dict, filename: str = "") -> dict:
    """NEW-116: import a previewed .dfritems file. Per item: import (keeps the DFR number it was given on the other
    desk), skip, merge (the number is already here: only custody entries not yet on that item are added; nothing on
    it is changed) or renumber (import it with the next free DFR number here). Nothing existing is overwritten; an
    item whose number is already here is skipped unless merge or renumber is chosen. Cases are matched by case number
    and created from the file's details when missing. The entries of one custody transaction stay one transaction;
    an entry already on the item (same transaction from the same source, or the same values) is not added again, so
    importing the same file twice adds nothing. Every import is logged."""
    if not re.fullmatch(r"[0-9a-f]{16}", str(token or "")):
        raise ValueError("Choose the items file again.")
    path = DATA / "imports" / f"{token}{ITEMS_SUFFIX}"
    if not path.is_file():
        raise NotFound("The previewed items file is no longer available. Choose it again.")
    data = read_items_file(path)
    choices = choices if isinstance(choices, dict) else {}
    lowered = {str(k).strip().lower(): str(v or "").strip().lower() for k, v in choices.items()}
    source = data.get("source") if isinstance(data.get("source"), dict) else {}
    source_id = str(source.get("id") or source.get("examiner") or source.get("app") or "file")
    case_details = {str(c.get("case_number") or "").strip().lower(): c for c in data.get("cases") or [] if isinstance(c, dict)}
    evidence_columns = {r[1] for r in conn.execute("PRAGMA table_info(evidence)")}
    allowed = evidence_columns - ITEM_SKIP - {"created"}
    done = {"imported": [], "renumbered": [], "merged": [], "skipped": [], "cases_created": [], "custody_added": 0}
    mapped = {}  # DFR number in the file (lower case) -> evidence id here
    try:
        for item in data["items"]:
            number = str(item["evidence_number"]).strip()
            choice = lowered.get(number.lower(), "")
            existing = _existing_item(conn, number)
            if choice not in IMPORT_CHOICES:
                choice = "skip" if existing else "import"
            if choice == "import" and existing:
                choice = "skip"  # never overwrite
            if choice == "merge" and not existing:
                choice = "import"
            if choice == "skip":
                done["skipped"].append(number)
                continue
            if choice == "merge":
                mapped[number.lower()] = existing["id"]
                done["merged"].append(number)
                continue
            case_number = str(item["case_number"]).strip()
            case = conn.execute("SELECT * FROM cases WHERE case_number = ? COLLATE NOCASE", (case_number,)).fetchone()
            if not case:
                details = {k: v for k, v in (case_details.get(case_number.lower()) or {}).items() if k not in CASE_SKIP and (v is None or isinstance(v, (str, int, float)))}
                details = {k: ("" if v is None else v) for k, v in details.items()}
                saved = save_case(conn, {**details, "case_number": case_number}, contacts=False)
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (saved["id"],)).fetchone()
                done["cases_created"].append(case_number)
            match = re.match(r"^(\d{4})", str(case["request_date"] or ""))
            case_year = int(match.group(1)) if match else date.today().year
            if choice == "renumber":
                seq, new_number = next_dfr(conn, case_year, setting(conn, "initials", ""))
                year = case_year
            else:
                year, seq = _number_parts(conn, number, case_year)
                new_number = number
            values = {k: v for k, v in item.items() if k in allowed and (v is None or isinstance(v, (str, int, float)))}
            values.update(case_id=case["id"], evidence_number=new_number, year=year, seq=seq, created=str(item.get("created") or now()))
            if "updated" in evidence_columns:
                values["updated"] = now()
            if "folder" in evidence_columns:
                values["folder"] = item_folder_name(new_number, values.get("make") or "", values.get("model") or "")
            keys = list(values)
            evidence_id = conn.execute(f"INSERT INTO evidence({', '.join(keys)}) VALUES({', '.join('?' for _ in keys)})", tuple(values.values())).lastrowid
            _insert_children(conn, "drives", evidence_id, item.get("drives"))
            _insert_children(conn, "acquisitions", evidence_id, item.get("acquisitions"))
            _merge_media(conn, evidence_id)  # NEW-118: an older export's source media fill the item's blank Hard drive fields
            mapped[number.lower()] = evidence_id
            if choice == "renumber":
                done["renumbered"].append(f"{number} -> {new_number}")
            else:
                done["imported"].append(number)
        for txn in data.get("custody") or []:
            if not isinstance(txn, dict):
                continue
            fields = {k: str(txn.get(k) or "").strip() for k in ("action", "from_person", "from_agency", "to_person", "to_agency", "notes", "at")}
            try:
                fields["at"] = parse_date(fields["at"]) or fields["at"]
            except ValueError:
                pass
            raw_txn = str(txn.get("txn") or json.dumps([fields, txn.get("items")], sort_keys=True))
            txn_id = "i" + hashlib.sha1(f"{source_id}:{raw_txn}".encode()).hexdigest()[:12]
            for number in txn.get("items") or []:
                evidence_id = mapped.get(str(number).strip().lower())
                if not evidence_id:
                    continue
                same = conn.execute("""SELECT 1 FROM custody WHERE evidence_id = ? AND (txn_id = ? OR (COALESCE(action, '') = ? AND COALESCE(at, '') = ?
                                       AND COALESCE(from_person, '') = ? AND COALESCE(from_agency, '') = ? AND COALESCE(to_person, '') = ?
                                       AND COALESCE(to_agency, '') = ? AND COALESCE(notes, '') = ?))""",
                                    (evidence_id, txn_id, fields["action"], fields["at"], fields["from_person"], fields["from_agency"],
                                     fields["to_person"], fields["to_agency"], fields["notes"])).fetchone()
                if same:
                    continue
                conn.execute("""INSERT INTO custody(evidence_id, action, from_person, from_agency, to_person, to_agency, at, notes, created, txn_id)
                                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                             (evidence_id, fields["action"], fields["from_person"], fields["from_agency"], fields["to_person"], fields["to_agency"],
                              fields["at"], fields["notes"], str(txn.get("created") or now()), txn_id))
                done["custody_added"] += 1
        conn.execute("""INSERT INTO item_imports(at, file_name, source, source_version, exported, items_imported, items_skipped, custody_added,
                        cases_created, details) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                     (now(), filename or path.name, " / ".join(str(source.get(k)) for k in ("examiner", "agency") if source.get(k)) or source_id,
                      str(source.get("version") or ""), str(data.get("exported") or ""), len(done["imported"]) + len(done["renumbered"]),
                      len(done["skipped"]), done["custody_added"], len(done["cases_created"]), json.dumps(done)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    path.unlink(missing_ok=True)
    return done


def items_import_log(conn, limit: int = 20) -> list[dict]:
    return [dict(row) for row in conn.execute("SELECT * FROM item_imports ORDER BY id DESC LIMIT ?", (limit,))]


class Handler(BaseHTTPRequestHandler):
    server_version = "DFRManager"

    def log_message(self, fmt, *args):
        return

    def send_json(self, payload, status=200):
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _locked_path(self) -> bool:
        path = urlparse(self.path).path
        return path not in UNLOCKED_PATHS and not path.startswith("/web/")

    def fail(self, conn, exc: Exception):
        safe_rollback(conn)
        status, message = friendly_error(exc)
        try:
            self.send_json({"error": message}, status)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def allowed_hosts(self) -> set[str]:
        return {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    def blocked(self, write: bool) -> str:
        """Return a reason when the request did not come from this desk's own page."""
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in self.allowed_hosts():
            return "Blocked: unexpected Host header."
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin and origin not in {f"http://{name}" for name in self.allowed_hosts()}:
            return "Blocked: the request came from another site."
        if write and not hmac.compare_digest(self.headers.get("X-DFR-Token") or "", SESSION_TOKEN):
            return "The desk restarted or this page is out of date. Reload the page and try again."
        return ""

    def send_index(self):
        raw = (WEB / "index.html").read_bytes()
        meta = f'<meta name="dfr-token" content="{SESSION_TOKEN}">'.encode()
        raw = raw.replace(b"</head>", meta + b"\n</head>", 1).replace(b"<title>DFR Manager</title>", f"<title>{APP_TITLE}</title>".encode(), 1)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def send_startup_error(self):
        """NEW-30: the data could not be opened safely (newer version, or an upgrade that was rolled back)."""
        page = (f"<!doctype html><html><head><meta charset='utf-8'><title>{APP_TITLE}</title><meta name=\"dfr-token\" content=\"{SESSION_TOKEN}\"></head>"
                "<body style='font-family:Arial,sans-serif;max-width:720px;margin:60px auto;line-height:1.5'>"
                f"<h2>{APP_NAME} {APP_VERSION} did not open your data</h2><p>{html.escape(STARTUP_ERROR)}</p>"
                f"<p>Data folder: <code>{html.escape(str(DATA))}</code></p>"
                "<button onclick=\"fetch('/api/shutdown',{method:'POST',headers:{'Content-Type':'application/json','X-DFR-Token':document.querySelector('meta[name=dfr-token]').content},body:'{}'}).then(()=>document.body.innerHTML='<p>Stopped. You can close this tab.</p>')\">Quit</button>"
                "</body></html>").encode()
        self.send_response(503)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(page)

    def send_file(self, path: Path, download=False, missing: str = ""):
        if not path.is_file():
            if missing:  # NEW-36: a file moved or deleted outside the desk gets a readable answer, not a bare 404
                self.send_json({"error": missing, "missing": True}, 404)
            else:
                self.send_error(404)
            return
        size = path.stat().st_size
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        if download:
            fallback = path.name.encode("ascii", "replace").decode("ascii").replace('"', "'").replace("?", "_")
            self.send_header("Content-Disposition", f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(path.name)}")
        self.end_headers()
        try:  # NEW-36: streamed in 1 MB chunks, never read whole into memory
            with path.open("rb") as handle:
                shutil.copyfileobj(handle, self.wfile, UPLOAD_CHUNK)
        except (BrokenPipeError, ConnectionResetError):
            return

    def spool_body(self) -> Path:
        """NEW-36: stream an upload body to a temporary file in the vault in 1 MB chunks (big evidence files never sit
        in memory). Runs before the request lock, so a long upload does not freeze the rest of the desk."""
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ValueError("Choose a file.")
        spool = vault_root(connect()) / ".dfr-incoming"  # connect() hands out the shared connection: never close it here
        spool.mkdir(parents=True, exist_ok=True)
        target = spool / f"{secrets.token_hex(8)}.part"
        remaining = length
        try:
            with target.open("wb") as handle:
                while remaining > 0:
                    chunk = self.rfile.read(min(UPLOAD_CHUNK, remaining))
                    if not chunk:
                        raise ValueError("The upload was interrupted before the whole file arrived.")
                    handle.write(chunk)
                    remaining -= len(chunk)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return target

    def place_upload(self, folder: Path, default: str = "file.bin", name: str = "") -> Path:
        """Move the spooled upload into its folder under a unique, safe name (name: use this name instead of the upload's)."""
        folder.mkdir(parents=True, exist_ok=True)
        target = unique_target(folder, name or safe_name(unquote(self.headers.get("X-Filename") or default), 150))
        shutil.move(str(self._spool), str(target))
        self._spool = None
        return target

    def body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        kind = self.headers.get("Content-Type", "")
        if "application/json" in kind:
            data = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
            return data
        return {"_raw": raw, "_filename": unquote(self.headers.get("X-Filename") or "upload.bin")}

    def send_thumb(self, file_id: int):
        """NEW-46: GET /api/files/<id>/thumb. Only the lookup holds the desk lock; making the thumbnail does not, so a
        page of thumbnails never stalls the rest of the desk."""
        reason = self.blocked(write=False)
        if reason:
            self.send_json({"error": reason}, 403)
            return
        with REQUEST_LOCK:
            row = connect().execute("SELECT path, filename FROM files WHERE id = ?", (file_id,)).fetchone()
        if not row:
            self.send_json({"error": "File not found."}, 404)
            return
        made = thumbs.thumbnail(Path(row["path"]), thumb_dir())
        if not made:
            self.send_json({"error": "No preview for this file."}, 415)
            return
        raw = made.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "private, max-age=600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        thumb = re.fullmatch(r"/api/files/(\d+)/thumb", urlparse(self.path).path)
        if thumb:
            return self.send_thumb(int(thumb.group(1)))
        if self._locked_path():
            with REQUEST_LOCK:
                return self._do_GET()
        return self._do_GET()

    def _do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        reason = self.blocked(write=False)
        if reason:
            self.send_json({"error": reason}, 403)
            return
        if path in ("/", "/index.html"):
            note_page()
            if STARTUP_ERROR:
                self.send_startup_error()
                return
            self.send_index()
            return
        if path.startswith("/web/"):
            root = WEB.resolve()
            target = (root / unquote(path[len("/web/"):])).resolve()
            if not target.is_relative_to(root) or target == root:
                self.send_error(404)
                return
            self.send_file(target)
            return
        if path == "/api/logo":
            mime = logo_mime()
            if mime:
                data = LOGO_PATH.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_error(404)
            return
        if path == "/favicon.ico":
            # NEW-32: the browser's default probe gets the app icon (the page links /web/icon-*.png).
            self.send_file(WEB / "dfr-manager.ico")
            return
        conn = connect()
        try:
            if path == "/api/bootstrap":
                note_page()
                self.send_json({
                    "setup_needed": setup_needed(conn),
                    "settings": public_settings(conn),
                    "crimes": CRIMES,
                    "types": EVIDENCE_TYPES,
                    "legal": LEGAL,
                    "priorities": PRIORITIES,
                    "statuses": CASE_STATUSES,
                    "roles": ROLES,
                    "storage_types": STORAGE_TYPES,
                    "conditions": CONDITIONS,
                    "legal_types": LEGAL_TYPES,
                    "contacts": list_contacts(conn),
                    "case_templates": list_case_templates(conn),
                    "photo_cleanup": cleanup_notice(conn),  # NEW-59: one-time notice of the thumbnail copies moved aside
                })
                return
            if path == "/api/contacts":
                self.send_json(list_contacts(conn))
                return
            if path == "/api/next-case":
                year = int(query.get("year", [date.today().year])[0] or date.today().year)
                self.send_json({"case_number": next_case_number(conn, year), "subfolder": setting(conn, "last_case_subfolder", "")})
                return
            if path == "/api/dfr-status":  # NEW-114
                self.send_json(dfr_status(conn, int(query.get("year", [date.today().year])[0] or date.today().year)))
                return
            if path == "/api/items-import/log":  # NEW-116
                self.send_json(items_import_log(conn))
                return
            if path == "/api/next-dfr":
                year = int(query.get("year", [date.today().year])[0] or date.today().year)
                seq, number = next_dfr(conn, year, setting(conn, "initials", ""))
                self.send_json({"evidence_number": number})
                return
            if path == "/api/search":
                self.send_json(desk_search(conn, query.get("q", [""])[0], limit=80))
                return
            if path == "/api/case-templates":
                self.send_json(list_case_templates(conn))
                return
            if path == "/api/stats/legal":  # NEW-37: Search Warrants / Subpoenas for the Stats screen
                self.send_json(legal_stats(conn, query.get("year", [""])[0], query.get("month", [""])[0], query.get("through_day", [""])[0]))
                return
            if path == "/api/passcodes":  # NEW-105
                self.send_json({"rows": passcode_rows(conn), "kinds": PASSCODE_KINDS, "sources": PASSCODE_SOURCES})
                return
            folders = re.fullmatch(r"/api/cases/(\d+)/folders", path)
            if folders:  # NEW-104: the Add file folder picker
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(folders.group(1)),)).fetchone()
                if not case:
                    raise NotFound("Case not found.")
                self.send_json({"folders": case_subfolders(conn, case), "default": DOCS, "case_folder": str(case_path(conn, case))})
                return
            if path == "/api/cases":
                agencies = agency_rows(conn)
                rows = [case_dict(row) for row in conn.execute("SELECT * FROM cases ORDER BY request_date DESC, id DESC")]
                for row in rows:
                    row["agency_short"] = abbreviate_agency(row.get("request_agency") or "", agencies)
                    row["officer_last"] = officer_last_name(row.get("request_officer_name") or "")
                self.send_json(rows)
                return
            match = re.fullmatch(r"/api/cases/(\d+)", path)
            if match:
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(match.group(1)),)).fetchone()
                if not case:
                    self.send_json({"error": "Case not found."}, 404)
                    return
                items = [
                    evidence_dict(conn, row)
                    for row in conn.execute("SELECT * FROM evidence WHERE case_id = ? ORDER BY year, seq", (case["id"],))
                ]
                if sync_custody_forms(conn, case):  # NEW-123: forms in Documents/Custody Forms are listed on the Files tab
                    conn.commit()
                files = [dict(row) for row in conn.execute("SELECT * FROM files WHERE case_id = ? ORDER BY id DESC", (case["id"],))]
                for row in files:  # NEW-36: a file moved or deleted outside the desk is flagged instead of failing later
                    row["missing"] = not Path(row["path"] or "").is_file()
                tasks = [dict(row) for row in conn.execute("SELECT * FROM tasks WHERE case_id = ? ORDER BY done, id", (case["id"],))]
                legal = [legal_dict(conn, row) for row in conn.execute("SELECT * FROM legal_docs WHERE case_id = ? ORDER BY id", (case["id"],))]
                shaped = case_dict(case)
                shaped["agency_short"] = abbreviate_agency(shaped.get("request_agency") or "", agency_rows(conn))
                shaped["officer_last"] = officer_last_name(shaped.get("request_officer_name") or "")
                shaped["folder_missing"] = not case_path(conn, case).is_dir()
                self.send_json({"case": shaped, "evidence": items, "files": files, "tasks": tasks, "legal": legal,
                                "status_history": case_status_history(conn, case["id"])})  # NEW-144
                return
            printables = re.fullmatch(r"/api/cases/(\d+)/printables", path)
            if printables:  # NEW-127
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(printables.group(1)),)).fetchone()
                if not case:
                    raise NotFound("Case not found.")
                self.send_json(case_printables(conn, case))
                return
            audit = re.fullmatch(r"/api/cases/(\d+)/custody-audit", path)
            if audit:  # NEW-125
                deleted = [{**dict(r), "file": json.loads(r["before_json"] or "{}")} for r in conn.execute(
                    "SELECT * FROM custody_audit WHERE case_id = ? AND op = 'form-delete' ORDER BY id", (int(audit.group(1)),))]  # NEW-129
                self.send_json({"rows": custody_audit_rows(conn, case_id=int(audit.group(1))), "form_deletes": deleted})
                return
            if path == "/api/evidence":
                rows = [
                    evidence_dict(conn, row)
                    for row in conn.execute("SELECT * FROM evidence ORDER BY year DESC, seq DESC")
                ]
                self.send_json(rows)
                return
            if path == "/api/reports/catalog":
                folder = templates_folder(conn)
                rows = list_templates(folder)
                recent = recent_templates(conn)
                self.send_json({"templates": rows, "defaults": {kind: suggested_template(kind, rows, recent) for kind in REPORT_KINDS},  # NEW-42
                                "heic": report_photos.heic_supported(),  # NEW-58: HEIC photos can be placed only with the plugin
                                "paragraphs": {
                    kind: paragraph_catalog(kind) for kind in (
                        "mobile_full", "mobile_portable", "pc_full", "pc_portable", "warrant"
                    )
                }})
                return
            if path == "/api/download":
                # NEW-85: inline=1 so the print-preview iframe can display the PDF instead of downloading it
                inline = (query.get("inline", [""])[0] or "").strip().lower() in ("1", "true", "yes")
                self.send_file(download_target(query.get("name", [""])[0]), download=not inline)
                return
            if path == "/api/backup/auto":
                # NEW-88: list of automatic backups (Settings > Backup)
                self.send_json({"folder": str(auto_backup_dir()), "backups": list_auto_backups(),
                                "last": (list_auto_backups() or [{}])[0].get("at", "")})
                return
            if path == "/api/backup":
                target = write_backup(conn)
                self.send_file(target, download=True)
                return
            remembered = re.fullmatch(r"/api/evidence/(\d+)/report-photos", path)
            if remembered:  # NEW-58: the item's photos and the Device photos last used in its report
                evidence = conn.execute("SELECT id FROM evidence WHERE id = ?", (int(remembered.group(1)),)).fetchone()
                if not evidence:
                    raise NotFound("Evidence item not found.")
                self.send_json({"photos": item_photos(conn, evidence["id"]), "slots": remembered_report_photos(conn, evidence["id"]),
                                "heic": report_photos.heic_supported()})
                return
            view = re.fullmatch(r"/api/files/(\d+)/view", path)
            if view:  # NEW-46: full-size picture shown in the page; only plain image types are served inline
                row = conn.execute("SELECT * FROM files WHERE id = ?", (int(view.group(1)),)).fetchone()
                if not row:
                    self.send_error(404)
                    return
                if Path(row["path"]).suffix.lower() not in thumbs.BROWSER_IMAGES:
                    self.send_json({"error": "This picture type cannot be shown in the page. Use Show in Explorer to open it."}, 415)
                    return
                self.send_file(Path(row["path"]), missing=f"{row['filename']} is no longer in the case folder (moved or deleted outside DFR Manager).")
                return
            export = re.fullmatch(r"/api/files/(\d+)/download", path)
            if export:
                row = conn.execute("SELECT * FROM files WHERE id = ?", (int(export.group(1)),)).fetchone()
                if not row:
                    self.send_error(404)
                    return
                self.send_file(Path(row["path"]), download=True, missing=f"{row['filename']} is no longer in the case folder (moved or deleted outside DFR Manager).")
                return
            legal = re.fullmatch(r"/api/legal/(\d+)/download", path)
            if legal:
                row = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (int(legal.group(1)),)).fetchone()
                if not row or not row["path"]:
                    self.send_json({"error": "No file has been uploaded for that record."}, 404)
                    return
                self.send_file(stored_path(conn, row["path"]), download=True, missing=f"{row['filename']} is no longer in the case folder (moved or deleted outside DFR Manager).")
                return
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            self.fail(conn, exc)

    def do_POST(self):
        self._spool = None
        if urlparse(self.path).path == "/api/page-closed":
            # NEW-36: sent by navigator.sendBeacon on pagehide, which cannot set headers: the token is the body.
            length = min(int(self.headers.get("Content-Length") or 0), 256)
            token = self.rfile.read(length).decode("utf-8", "replace").strip() if length else ""
            if self.blocked(write=False) or not hmac.compare_digest(token, SESSION_TOKEN):
                self.send_json({"error": "Blocked."}, 403)
                return
            note_page_closed()
            self.send_json({"ok": True})
            return
        if STREAMED_UPLOADS.fullmatch(urlparse(self.path).path):
            reason = self.blocked(write=True)
            if reason:
                self.send_json({"error": reason}, 403)
                return
            try:
                self._spool = self.spool_body()
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            except OSError as exc:
                self.send_json({"error": f"Could not receive the file: {exc}"}, 500)
                return
        try:
            if self._locked_path():
                with REQUEST_LOCK:
                    return self._do_POST()
            return self._do_POST()
        finally:
            if self._spool is not None:
                Path(self._spool).unlink(missing_ok=True)

    def _do_POST(self):
        path = urlparse(self.path).path
        reason = self.blocked(write=True)
        if reason:
            self.send_json({"error": reason}, 403)
            return
        try:
            payload = {} if getattr(self, "_spool", None) else self.body()
        except ValueError:
            self.send_json({"error": "The request body was not valid JSON."}, 400)
            return
        if path == "/api/shutdown":
            self.send_json({"ok": True})
            stop_process()
            return
        if path == "/api/heartbeat":
            note_page()
            self.send_json({"ok": True})
            return
        if path == "/api/window-state":
            # NEW-77: the app window's size, place and maximized state, kept in this computer's data folder (not the
            # vault). A page in the default browser (no Chrome/Edge app window) is not the desk's window: not kept.
            if APP_WINDOW.get("mode") == "browser":
                self.send_json({"ok": True, "saved": False})
                return
            try:
                saved = window_state.save(DATA, payload)
            except OSError as exc:
                self.send_json({"error": f"Could not keep the window size: {exc}"}, 500)
                return
            self.send_json({"ok": True, "saved": bool(saved)})
            return
        conn = connect()
        try:
            if path == "/api/setup":
                apply_setup(conn, payload)
                conn.commit()
                self.send_json({"ok": True, "settings": public_settings(conn)})
                return
            if path == "/api/logo":
                raw = payload.get("_raw")
                if not raw:
                    raise ValueError("Choose a logo file.")
                if image_mime(raw) is None:
                    raise ValueError("The logo must be a PNG, JPEG, GIF, WEBP or BMP image.")
                LOGO_PATH.write_bytes(raw)
                self.send_json({"ok": True})
                return
            if path == "/api/stats-export":
                target = export_stats(conn)
                self.send_json({"filename": target.name, "download": f"/api/download?name={target.name}"})
                return
            if path == "/api/update":
                if not payload.get("_raw"):
                    raise ValueError("Choose an update file (.dfrupdate).")
                self.send_json(install_update(payload["_raw"]))
                return
            if path == "/api/open-data-folder":
                open_path(str(DATA))
                self.send_json({"ok": True})
                return
            if path == "/api/backup/import":
                raw = payload.get("_raw")
                if not raw:
                    raise ValueError("Choose a backup zip.")
                result = restore_backup(raw)
                conn = connect()
                self.send_json({"ok": True, **result, "setup_needed": setup_needed(conn), "settings": public_settings(conn)})
                return
            if path == "/api/backup/open-folder":
                # NEW-88: open the Auto Backups folder in Explorer
                auto_backup_dir().mkdir(parents=True, exist_ok=True)
                open_path(str(auto_backup_dir()))
                self.send_json({"ok": True, "path": str(auto_backup_dir())})
                return
            if path == "/api/backup/restore-auto":
                # NEW-88: restore a named zip from Auto Backups (the current data is safety-copied first)
                raw = auto_backup_file((payload.get("name") or "").strip()).read_bytes()
                result = restore_backup(raw)
                conn = connect()
                self.send_json({"ok": True, **result, "setup_needed": setup_needed(conn), "settings": public_settings(conn)})
                return
            if path == "/api/backup/undo-restore":
                result = undo_restore(payload.get("name") or "")
                conn = connect()
                self.send_json({"ok": True, **result, "setup_needed": setup_needed(conn), "settings": public_settings(conn)})
                return
            if path == "/api/browse":
                kind = payload.get("kind") or "folder"
                # NEW-47: the templates folder Browse uses the Explorer-style folder window, opened in the current folder
                start = str(payload.get("start") or "") if kind == "vault-folder" else ""
                if kind == "case-file":  # NEW-142: starts in the case folder of the file being relocated
                    start = str(relocate_start(conn, str(payload.get("record") or ""), int(payload.get("id") or 0)))
                self.send_json({"path": browse(kind, start, str(payload.get("title") or "")[:120])})
                return
            if path == "/api/browse-vault":
                case_id = payload.get("case_id")
                self.send_json(pick_vault_folder(conn, payload.get("start") or "", int(case_id) if str(case_id or "").isdigit() else None))
                return
            if path == "/api/photo-cleanup/ack":  # NEW-59: the notice was read
                summary = json.loads(setting(conn, CLEANUP_KEY, "") or "{}") or {}
                summary["acknowledged"] = True
                set_setting(conn, CLEANUP_KEY, json.dumps(summary))
                conn.commit()
                self.send_json({"ok": True})
                return
            if path == "/api/open-path":
                open_path(payload.get("path") or "")
                self.send_json({"ok": True})
                return
            if path == "/api/contacts":
                values = _contact_values(payload)
                contact_id = insert_contact(conn, values)
                conn.commit()
                self.send_json(contact_dict(conn.execute("SELECT * FROM officer_contacts WHERE id = ?", (contact_id,)).fetchone()))
                return
            if path == "/api/case-templates":
                saved = save_case_template(conn, payload)
                conn.commit()
                self.send_json(saved)
                return
            if path == "/api/reports/precheck":
                evidence_id = int(payload.get("evidence_id") or 0)
                row = conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
                if not row:
                    raise NotFound("Evidence item not found.")
                item = evidence_dict(conn, row)
                case_row = conn.execute("SELECT * FROM cases WHERE id = ?", (item["case_id"],)).fetchone()
                case = case_dict(case_row) if case_row else {}
                kind = payload.get("kind") or ""
                if kind not in REPORT_KINDS:
                    # still report warnings for a typo; default to the item's usual flow
                    kind = "warrant" if item.get("evidence_type") == "SW Data" else "mobile_full" if item.get("evidence_type") == "Etech" else "pc_full" if item.get("evidence_type") == "CPU" else "pc_portable"
                no_extraction = payload.get("no_extraction") in (True, 1, "1", "Yes", "yes")
                no_exam = payload.get("no_exam") in (True, 1, "1", "Yes", "yes") if "no_exam" in payload else bool(item.get("no_exam"))
                self.send_json({"warnings": report_precheck(conn, item, case, kind, payload.get("template") or "", no_extraction, no_exam)})
                return
            if path == "/api/cases":
                saved = save_case(conn, payload)
                conn.commit()
                self.send_json(saved)
                return
            if path == "/api/tasks":
                title = (payload.get("title") or "").strip()
                if not title:
                    raise ValueError("Enter a task.")
                cur = conn.execute(
                    "INSERT INTO tasks(case_id, title, done, created, updated) VALUES(?,?,0,?,?)",
                    (int(payload.get("case_id") or 0), title, now(), now()),
                )
                conn.commit()
                self.send_json(dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()))
                return
            if path == "/api/evidence":
                saved = save_evidence(conn, payload)
                conn.commit()
                self.send_json(saved)
                return
            if path == "/api/acquisitions":
                evidence_id = int(payload.get("evidence_id") or 0)
                if not conn.execute("SELECT 1 FROM evidence WHERE id = ?", (evidence_id,)).fetchone():
                    raise NotFound("Evidence item not found.")
                payload["volume"], payload["scale"] = clean_volume(payload.get("volume"), payload.get("scale"), "Extraction volume")
                cur = conn.execute(
                    """INSERT INTO acquisitions(evidence_id, acquire_date, software, software_version, volume, scale, original_path, working_path, extraction_type, extraction_serial, media_model, media_serial, log_file, log_source, created)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        evidence_id, parse_date(payload.get("acquire_date")), payload.get("software") or "",
                        payload.get("software_version") or "", payload.get("volume") or "", payload.get("scale") or "GB",
                        clean_location(payload.get("original_path")), clean_location(payload.get("working_path")), payload.get("extraction_type") or "",
                        payload.get("extraction_serial") or "", "", "", *clean_log_link(payload), now(),  # NEW-139
                    ),
                )
                # NEW-118: the source media go to the item's Hard drive model / serial (blanks filled, never overwritten)
                link_media(conn, cur.lastrowid, {key: payload.get(key) or "" for key, _ in MEDIA_FIELDS})
                conn.commit()
                saved_acq = dict(conn.execute("SELECT * FROM acquisitions WHERE id = ?", (cur.lastrowid,)).fetchone())
                media_view(conn, conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence_id,)).fetchone(), [saved_acq])
                self.send_json(saved_acq)
                return
            if path == "/api/artifacts/scan":
                self.send_json(scan_axiom(payload.get("path"), payload.get("evidence_type")))
                return
            if path == "/api/cellebrite/scan":  # NEW-76
                self.send_json(scan_cellebrite(payload.get("path")))
                return
            if path == "/api/cellebrite/scan-file":  # NEW-76: a Cellebrite report dropped on Read Cellebrite report
                if not self._spool:
                    raise ValueError("Drop one Cellebrite report file (.ufdr, report.xml, .xlsx, .html or .pdf).")
                self.send_json(scan_dropped_cellebrite(Path(self._spool), unquote(self.headers.get("X-Filename") or "")))
                return
            if path == "/api/artifacts/scan-file":  # NEW-65: an AXIOM report dropped on Read Axiom report
                if not self._spool:
                    raise ValueError("Drop one AXIOM report file (Report.html or Export.xml).")
                self.send_json(scan_dropped_axiom(Path(self._spool), unquote(self.headers.get("X-Filename") or ""), unquote(self.headers.get("X-Evidence-Type") or "")))
                return
            if path == "/api/acquisitions/find-log":  # NEW-139: is the log that was read in this folder?
                self.send_json(find_log(payload.get("folder") or "", payload.get("file") or "", payload.get("sha256") or ""))
                return
            match = re.fullmatch(r"/api/acquisitions/(\d+)/log-link", path)
            if match:  # NEW-139: reconnect a broken log link (a file, or the folder that holds it)
                saved = relink_log(conn, int(match.group(1)), payload)
                conn.commit()
                self.send_json(saved)
                return
            if path == "/api/acquisitions/import":
                if not payload.get("_raw"):
                    raise ValueError("Choose an extraction file.")
                parsed = parse_extraction(payload.get("_filename") or "", payload.get("_raw") or b"")
                device = parsed.get("device") or {}
                self.send_json({
                    "software": parsed.get("software") or "",
                    "software_version": parsed.get("software_version") or "",
                    "acquire_date": parsed.get("acquire_date") or "",
                    "volume": parsed.get("acquisition_size") or device.get("size_text") or "",
                    "scale": parsed.get("acquisition_scale") or device.get("size_scale") or "GB",
                    # NEW-109: a computer imaging log's drive / media goes to media_model / media_serial, never make / model / serial
                    "make": "" if parsed.get("media") else device.get("brand") or "",
                    "model": "" if parsed.get("media") else device.get("model") or "",
                    "serial": "" if parsed.get("media") else device.get("unique_id") or "",
                    "media_model": (parsed.get("media") or {}).get("model") or "",
                    "media_serial": (parsed.get("media") or {}).get("serial") or "",
                    "note": parsed.get("note") or "",
                    "extraction_type": parsed.get("extraction_type") or "",
                    "extraction_serial": parsed.get("extraction_serial") or "",  # NEW-70: TX1 S/N
                    "original_path": parsed.get("original_path") or "",  # NEW-70: TX1 Image Destination
                    "fields": parsed.get("fields") or [],
                    "kind": parsed.get("kind") or "",  # NEW-36: lets the page ask for the other Cellebrite PDF
                    # NEW-139: an imaging log is linked, not stored: its name and SHA-256 let the page find it in the folder
                    "log_file": Path(str(payload.get("_filename") or "").replace("\\", "/")).name if parsed.get("is_log") else "",
                    "log_sha256": hashlib.sha256(payload.get("_raw") or b"").hexdigest() if parsed.get("is_log") else "",
                })
                return
            if path == "/api/custody":
                ids = payload.get("evidence_ids") or []
                if not ids:
                    raise ValueError("Select at least one evidence item.")
                ids = id_list(ids)
                for evidence_id in ids:
                    if not conn.execute("SELECT 1 FROM evidence WHERE id = ?", (evidence_id,)).fetchone():
                        raise NotFound(f"Evidence item {evidence_id} was not found. Nothing was recorded.")
                txn_id = "t" + secrets.token_hex(6)  # NEW-110: the entries logged together are one transaction
                logged = now()
                for evidence_id in ids:
                    conn.execute(
                        "INSERT INTO custody(evidence_id, action, from_person, from_agency, to_person, to_agency, at, notes, created, txn_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (
                            int(evidence_id), payload.get("action") or "Transfer", (payload.get("from_person") or "").strip(),
                            (payload.get("from_agency") or "").strip(), (payload.get("to_person") or "").strip(),
                            (payload.get("to_agency") or "").strip(), parse_date(payload.get("at")) or today(), payload.get("notes") or "", logged, txn_id,
                        ),
                    )
                conn.commit()
                self.send_json({"ok": True, "count": len(ids), "txn_id": txn_id})
                return
            photo = re.fullmatch(r"/api/evidence/(\d+)/photos", path)
            if photo:
                evidence = conn.execute("SELECT * FROM evidence WHERE id = ?", (int(photo.group(1)),)).fetchone()
                if not evidence:
                    raise NotFound("Evidence item not found.")
                if not self._spool:
                    raise ValueError("Choose a photo.")
                sent_name = unquote(self.headers.get("X-Filename") or "photo.jpg")
                if not thumbs.is_image(sent_name):  # NEW-57: several files can be dropped at once; only pictures are photos
                    raise ValueError(f"{Path(sent_name).name} is not a picture (JPEG, PNG, HEIC, GIF, BMP, WebP or TIFF), so it was not added as a photo.")
                # NEW-58 / NEW-59: a photo already on the item (same bytes) is reused, never saved twice; a thumbnail of
                # one of the case's pictures (dragged in the page and dropped back as a file) stands for that picture
                same = same_item_photo(conn, evidence["id"], Path(self._spool))
                source = None if same else preview_source(conn, evidence["case_id"], Path(self._spool))
                if source is not None:
                    same = next((photo for photo in item_photos(conn, evidence["id"]) if photo["id"] == source["id"]), None)
                    if same is None:
                        Path(self._spool).unlink(missing_ok=True)
                        self._spool = None
                        raise ValueError(f"{Path(sent_name).name} is only the preview of {source['filename']}, so it was not added. Add the photo itself from its folder.")
                if same:
                    Path(self._spool).unlink(missing_ok=True)
                    self._spool = None
                    self.send_json({**same, "reused": True, "preview_of": bool(source)})
                    return
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (evidence["case_id"],)).fetchone()
                # NEW-59b: saved byte for byte under the picked name ('name (2).jpg' only when a different file has it)
                target = self.place_upload(item_folder(conn, case, evidence) / "Photos", "photo.jpg")
                keep_modified_time(target, self.headers.get("X-Last-Modified"))
                file_id = record_file(conn, case["id"], evidence["id"], target, "photo")
                conn.commit()
                added = next((photo for photo in item_photos(conn, evidence["id"]) if photo["id"] == file_id), {})
                self.send_json({**added, "id": file_id, "filename": target.name, "path": str(target), "reused": False})
                return
            if path == "/api/files":
                case_id = int(self.headers.get("X-Case-Id") or payload.get("case_id") or 0)
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
                if not case:
                    raise ValueError("Choose a case.")
                if not self._spool:
                    raise ValueError("Choose a file.")
                source = preview_source(conn, case["id"], Path(self._spool))  # NEW-59: a dragged thumbnail is not a new file
                if source is not None:
                    Path(self._spool).unlink(missing_ok=True)
                    self._spool = None
                    raise ValueError(f"This is only the preview of {source['filename']}, which is already in this case, so it was not added.")
                # NEW-104 (1.0.24): into the folder picked on the page (X-Folder, relative to the case folder; the page
                # always asks, with Documents preselected; '.' is the case folder itself).
                folder = upload_subfolder(conn, case, self.headers.get("X-Folder"))
                # NEW-128: Documents\Custody Forms takes PDFs and pictures (scanned, hand-signed forms), listed as
                # custody forms; a same-named file is never replaced (unique_target adds ' (2)').
                custody_upload = is_custody_forms_folder(conn, case, folder)
                if custody_upload:
                    wanted = unquote(self.headers.get("X-Filename") or "")
                    if Path(wanted).suffix.lower() not in CUSTODY_UPLOAD_TYPES:
                        Path(self._spool).unlink(missing_ok=True)
                        self._spool = None
                        raise ValueError(CUSTODY_UPLOAD_REFUSED)
                target = self.place_upload(folder)
                keep_modified_time(target, self.headers.get("X-Last-Modified"))
                file_id = record_file(conn, case["id"], None, target, "custody" if custody_upload else "file")
                conn.commit()
                self.send_json({"id": file_id, "filename": target.name, "size": target.stat().st_size, "kind": "custody" if custody_upload else "file", "path": str(target)})
                return
            if path == "/api/passcodes":  # NEW-105
                saved = save_passcode(conn, payload)
                conn.commit()
                self.send_json(saved)
                return
            if path == "/api/legal":
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(payload.get("case_id") or 0),)).fetchone()
                if not case:
                    raise NotFound("Case not found.")
                record_type = payload.get("record_type") or ""
                check_choice("Record type", record_type, list(LEGAL_TYPES))
                name = (payload.get("record_name") or "").strip() or record_type
                if len(name) > 150:
                    raise ValueError("The record name is too long (150 characters at most).")
                stamp = now()
                record_date = parse_date(payload.get("record_date")) or ""  # NEW-37: the user's date ('' = undated)
                link_to = int(payload.get("link_to") or 0)  # NEW-97: add it straight into the set of that record
                if link_to:
                    other = conn.execute("SELECT * FROM legal_docs WHERE id = ? AND case_id = ?", (link_to, case["id"])).fetchone()
                    if not other:
                        raise NotFound("The record to link to was not found on this case.")
                    _check_set_types([*{r["id"]: r for r in [*set_members(conn, other["set_id"]), other]}.values(),
                                      {"record_type": record_type, "record_name": name}])
                cur = conn.execute(
                    "INSERT INTO legal_docs(case_id, record_type, record_name, record_date, created, updated) VALUES(?,?,?,?,?,?)",
                    (case["id"], record_type, name, record_date, stamp, stamp),
                )
                if link_to:
                    try:
                        link_legal(conn, link_to, cur.lastrowid)
                    except Exception:
                        conn.rollback()
                        raise
                conn.commit()
                self.send_json(legal_dict(conn, conn.execute("SELECT * FROM legal_docs WHERE id = ?", (cur.lastrowid,)).fetchone()))
                return
            plan_m = re.fullmatch(r"/api/legal/(\d+)/rename-plan", path)
            if plan_m:  # NEW-97: what a rename would change on disk (the page asks before the PATCH)
                row = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (int(plan_m.group(1)),)).fetchone()
                if not row:
                    raise NotFound("That legal record was not found.")
                same_type = (payload.get("record_type") or row["record_type"]) == row["record_type"]
                name = (payload.get("record_name") or "").strip()
                plan = legal_rename_plan(conn, row, name) if (same_type and name and name != row["record_name"]) else {}
                self.send_json(plan_dict(plan))
                return
            set_m = re.fullmatch(r"/api/legal-sets/(\d+)/(rename-plan|rename)", path)
            if set_m:  # NEW-97: Rename set: the set folder and every member path, one transaction
                member = conn.execute("SELECT * FROM legal_docs WHERE set_id = ? ORDER BY id", (int(set_m.group(1)),)).fetchone()
                if not member:
                    raise NotFound("That search warrant set was not found.")
                folder = safe_name((payload.get("folder") or "").strip(), 80)
                if not folder:
                    raise ValueError("Enter a folder name for the set.")
                plan = legal_rename_plan(conn, member, member["record_name"], new_set_folder=folder)
                if set_m.group(2) == "rename-plan":
                    self.send_json(plan_dict(plan))
                    return
                if plan:
                    try:
                        apply_legal_rename(conn, member, plan, action="rename set")
                    except Exception:
                        conn.rollback()
                        raise
                conn.commit()
                self.send_json({"ok": True, "folder": folder})
                return
            linked = re.fullmatch(r"/api/legal/(\d+)/(link|unlink)", path)
            if linked:  # NEW-97: link two records into a set (files move into the set folder) or take one out
                try:
                    if linked.group(2) == "link":
                        result = link_legal(conn, int(linked.group(1)), int(payload.get("with") or 0))
                    else:
                        result = unlink_legal(conn, int(linked.group(1)))
                except Exception:
                    conn.rollback()
                    raise
                conn.commit()
                self.send_json(legal_dict(conn, conn.execute("SELECT * FROM legal_docs WHERE id = ?", (int(linked.group(1)),)).fetchone()))
                return
            legal = re.fullmatch(r"/api/legal/(\d+)/(file|open-folder)", path)
            if legal:
                row = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (int(legal.group(1)),)).fetchone()
                if not row:
                    raise NotFound("That legal record was not found.")
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
                case_folder(conn, case)
                folder = legal_dir(conn, case, row)  # NEW-97: a linked record's file goes to its set folder
                if legal.group(2) == "open-folder":
                    folder.mkdir(parents=True, exist_ok=True)
                    open_path(str(folder))
                    self.send_json({"path": str(folder)})
                    return
                if not self._spool:
                    raise ValueError("Choose a file.")
                old = stored_path(conn, row["path"]) if row["path"] else None
                wanted = user_filename(row, unquote(self.headers.get("X-Filename") or ""))  # NEW-97: named by the record's name
                target = self.place_upload(folder, name=wanted)
                if old and old.is_file() and old.resolve() != target.resolve():
                    old.unlink()  # one file per record: the new upload replaces the old one
                    if wanted and target.name != wanted and not (folder / wanted).exists():
                        os.rename(target, folder / wanted)  # the replaced file had that name: take it over
                        target = folder / wanted
                if old and not old.exists():
                    remove_if_empty(old.parent, case_path(conn, case))
                conn.execute(
                    "UPDATE legal_docs SET filename = ?, path = ?, size = ?, folder = ?, updated = ? WHERE id = ?",
                    (target.name, vault_relative(conn, target), target.stat().st_size,
                     "" if row["set_id"] or row["record_type"] == "Subpoena" else folder.name, now(), row["id"]),
                )
                conn.commit()
                self.send_json(legal_dict(conn, conn.execute("SELECT * FROM legal_docs WHERE id = ?", (row["id"],)).fetchone()))
                return
            opened = re.fullmatch(r"/api/cases/(\d+)/open-folder", path)
            if opened:  # NEW-62: the case folder in the vault
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(opened.group(1)),)).fetchone()
                if not case:
                    raise NotFound("Case not found.")
                self.send_json({"path": str(open_location(conn, "case", case))})
                return
            if path == "/api/reports/open-folder":  # NEW-62: Settings > Vault > Report save location
                self.send_json({"path": str(open_location(conn, "reports"))})
                return
            close = re.fullmatch(r"/api/cases/(\d+)/close", path)
            if close:
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(close.group(1)),)).fetchone()
                if not case:
                    raise NotFound("Case not found.")
                # NEW-36: open tasks do not block closing. NEW-144: the close is recorded in the case history.
                close_case_row(conn, case, str(payload.get("reason") or ""))
                conn.commit()
                open_tasks = conn.execute("SELECT COUNT(*) AS n FROM tasks WHERE case_id = ? AND done = 0", (case["id"],)).fetchone()["n"]
                self.send_json({**case_dict(conn.execute("SELECT * FROM cases WHERE id = ?", (case["id"],)).fetchone()), "open_tasks": open_tasks})
                return
            reopen = re.fullmatch(r"/api/cases/(\d+)/reopen", path)
            if reopen:  # NEW-144: Reopen Case (an optional reason); closed cases are not locked, this restores Open
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(reopen.group(1)),)).fetchone()
                if not case:
                    raise NotFound("Case not found.")
                reopen_case_row(conn, case, str(payload.get("reason") or ""))
                conn.commit()
                open_tasks = conn.execute("SELECT COUNT(*) AS n FROM tasks WHERE case_id = ? AND done = 0", (case["id"],)).fetchone()["n"]
                self.send_json({**case_dict(conn.execute("SELECT * FROM cases WHERE id = ?", (case["id"],)).fetchone()), "open_tasks": open_tasks})
                return
            if path == "/api/export/fpr":
                raw = payload.get("_raw")
                if not raw:
                    raise ValueError("Choose the FPR template file.")
                header = self.headers.get("X-Evidence-Ids") or ""
                ids = id_list(header.split(",")) or None
                target = export_fpr(conn, ids, raw)
                self.send_json({"filename": target.name, "download": f"/api/download?name={target.name}", "notes": EXPORT_NOTES.get("fpr") or []})
                return
            if path == "/api/items-export":  # NEW-116
                target = export_items(conn, payload.get("evidence_ids") or [])
                self.send_json({"filename": target.name, "download": f"/api/download?name={target.name}"})
                return
            if path == "/api/items-import/preview":  # NEW-116: the file is streamed (STREAMED_UPLOADS)
                if not self._spool:
                    raise ValueError("Choose an items file (.dfritems).")
                try:
                    preview = items_import_preview(conn, Path(self._spool), unquote(self.headers.get("X-Filename") or ""))
                finally:
                    Path(self._spool).unlink(missing_ok=True)
                    self._spool = None
                self.send_json(preview)
                return
            if path == "/api/items-import/apply":  # NEW-116
                done = items_import_apply(conn, payload.get("token") or "", payload.get("choices") or {}, str(payload.get("file") or ""))
                self.send_json(done | {"log": items_import_log(conn, 5)})
                return
            if path == "/api/custody/remove":  # NEW-125: confirmed, with a reason; the originals are kept
                lines = remove_custody(conn, payload)
                conn.commit()
                write_custody_log(lines)
                self.send_json({"ok": True, "removed": len(lines)})
                return
            relinked = re.fullmatch(r"/api/(files|legal)/(\d+)/(relocate|unlist)", path)
            if relinked:  # NEW-142: a missing file: Relocate (relink) or Remove From List (record only)
                out = relink_case_file(conn, relinked.group(1), int(relinked.group(2)), relinked.group(3), payload)
                conn.commit()
                self.send_json(out)
                return
            opened_file = re.fullmatch(r"/api/(files|legal)/(\d+)/open", path)
            if opened_file:  # NEW-126: the default program opens the file (only inside the case folder)
                table = "files" if opened_file.group(1) == "files" else "legal_docs"
                row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (int(opened_file.group(2)),)).fetchone()
                if not row:
                    raise NotFound("That file was not found.")
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
                if not case:
                    raise OutsideCase("That file is not on a case, so it is not opened from here.")
                target = case_file_target(conn, case, row["path"])
                open_in_viewer(target)
                self.send_json({"ok": True, "opened": target.name})
                return
            bundle = re.fullmatch(r"/api/cases/(\d+)/(print-bundle|print-folder)", path)
            if bundle:  # NEW-127
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(bundle.group(1)),)).fetchone()
                if not case:
                    raise NotFound("Case not found.")
                if bundle.group(2) == "print-folder":
                    start = str(payload.get("start") or "") or str(case_folder(conn, case) / DOCS)
                    chosen = browse("vault-folder", start=start, title="Choose the folder for the combined PDF")
                    self.send_json({"path": chosen, "cancelled": not chosen})
                    return
                try:
                    out = print_bundle(conn, case, payload)
                except FileExistsError as exc:
                    safe_rollback(conn)
                    self.send_json({"error": str(exc), "exists": True}, 409)
                    return
                conn.commit()
                self.send_json(out)
                return
            if path == "/api/print/open":  # NEW-127: the combined PDF in the default PDF viewer (to print from there)
                open_in_viewer(download_target(str(payload.get("name") or "")))
                self.send_json({"ok": True})
                return
            if path == "/api/custody/transaction":  # NEW-110: one transaction's form (saved, or the unsaved entry)
                target, saved = custody_transaction_report(conn, payload)
                conn.commit()
                self.send_json({"filename": target.name, "download": f"/api/download?name={target.name}", "saved": str(saved) if saved else ""})
                return
            if path == "/api/settings/sync":  # NEW-111
                save_sync_settings(conn, payload)
                conn.commit()
                self.send_json(public_settings(conn))
                return
            if path == "/api/sync-list/now":  # NEW-111: Update now
                result = write_synced_list(conn, reason="manual")
                self.send_json(result | {"settings": public_settings(conn)})
                return
            if path == "/api/custody/report":
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (int(payload.get("case_id") or 0),)).fetchone()
                if not case:
                    raise NotFound("Case not found.")
                try:
                    target, saved = custody_report(
                        conn, case, id_list(payload.get("evidence_ids") or []),
                        bool(payload.get("save_copy")), copy_from=str(payload.get("copy_from") or ""),
                        filename=str(payload.get("filename") or ""), overwrite=bool(payload.get("overwrite")),  # NEW-133
                    )
                except FileExistsError as exc:
                    safe_rollback(conn)
                    self.send_json({"error": str(exc), "exists": True}, 409)
                    return
                conn.commit()
                total = conn.execute("SELECT COUNT(*) FROM evidence WHERE case_id = ?", (case["id"],)).fetchone()[0]
                chosen = len(set(id_list(payload.get("evidence_ids") or []))) or total
                self.send_json({"filename": target.name, "download": f"/api/download?name={target.name}", "saved": str(saved) if saved else "",
                                "saved_name": saved.name if saved else "", "listed": bool(saved),
                                "suggested": custody_default_name(case, chosen, total)})  # NEW-133: the editable default name
                return
            if path == "/api/export/dfr":
                ids = id_list(payload.get("evidence_ids") or []) or None
                target = export_dfr(conn, ids)
                self.send_json({"filename": target.name, "download": f"/api/download?name={target.name}"})
                return
            if path == "/api/reports/generate":
                evidence = conn.execute("SELECT * FROM evidence WHERE id = ?", (int(payload.get("evidence_id") or 0),)).fetchone()
                if not evidence:
                    raise ValueError("Choose an evidence item.")
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (evidence["case_id"],)).fetchone()
                if payload.get("kind"):
                    check_choice("Report kind", payload.get("kind"), REPORT_KINDS)
                try:
                    target = report_file(conn, case, evidence, payload.get("kind") or default_flow(evidence["evidence_type"]), payload.get("template") or "", payload)
                    # NEW-87: a change to the Write report checkbox is stored on the item only after the report is written
                    if "no_extraction" in payload:
                        conn.execute(
                            "UPDATE evidence SET no_extraction = ?, updated = ? WHERE id = ?",
                            (1 if payload.get("no_extraction") in (True, 1, "1", "Yes", "yes") else 0, now(), evidence["id"]),
                        )
                    if "no_exam" in payload:  # NEW-134: the same for No exam conducted
                        conn.execute(
                            "UPDATE evidence SET no_exam = ?, updated = ? WHERE id = ?",
                            (1 if payload.get("no_exam") in (True, 1, "1", "Yes", "yes") else 0, now(), evidence["id"]),
                        )
                except FileExistsError as exc:
                    safe_rollback(conn)
                    self.send_json({"error": str(exc), "exists": True}, 409)
                    return
                except LogLinkBroken as exc:  # NEW-139: the page offers to reconnect the log, use the summary, or cancel
                    safe_rollback(conn)
                    self.send_json({"error": str(exc), "log_link_broken": True, "broken": exc.broken}, 409)
                    return
                except ReportFolderUnavailable as exc:  # NEW-61: the page offers the vault this once or another folder
                    safe_rollback(conn)
                    self.send_json({"error": str(exc), "folder_unavailable": True, "folder": exc.folder}, 409)
                    return
                remember_template(conn, payload.get("kind") or default_flow(evidence["evidence_type"]), payload.get("template") or "")  # NEW-42
                conn.commit()
                one_off = bool(str(payload.get("folder") or "").strip()) and payload.get("save_to") != "vault"
                remembered = False
                if one_off and payload.get("remember_folder"):
                    # NEW-74: "Use this folder for all reports" ticked: the NEW-61 setting now points at this folder
                    set_report_folder(conn, "custom", str(target.parent))
                    remembered = True
                self.send_json({"filename": target.name, "path": str(target), "folder": str(target.parent),
                                "location": "custom" if (one_off or report_location(conn) == "custom") and payload.get("save_to") != "vault" else "vault",
                                "remembered": remembered, "settings": public_settings(conn) if remembered else None,
                                "warnings": REPORT_WARNINGS.get("last", [])})
                return
            if path == "/api/reports/paragraphs":
                check_paragraph(payload.get("text") or "")
                save_paragraph(payload.get("kind") or "", payload.get("key") or "", payload.get("text") or "")
                self.send_json({"ok": True})
                return
            if path == "/api/reports/paragraphs/revert":
                revert_paragraphs(payload.get("kind") or "", payload.get("key") or "")
                self.send_json({"ok": True})
                return
            if path == "/api/settings":
                for key in ("examiner_name", "examiner_title", "initials", "agency", "location", "vault_name", "theme", "dfr_prefix", "dfr_year", "dfr_hyphen", "dfr_digits", "dfr_suffix", "dfr_suffix_text"):
                    if key in payload:
                        value = payload.get(key) or ""
                        if key == "initials":
                            value = initials_of(value)
                        if key == "dfr_digits":
                            if not str(value or "3").strip().isdigit():
                                raise ValueError("DFR digits must be a whole number from 2 to 5.")
                            value = str(max(2, min(5, int(value or 3))))
                        set_setting(conn, key, value)
                if any(key in payload for key in ("case_template", "case_prefix", "case_suffix")):
                    template, prefix, suffix = case_template(conn)
                    template = payload.get("case_template", template) or ""
                    prefix = (payload.get("case_prefix", prefix) or "").strip()
                    suffix = (payload.get("case_suffix", suffix) or "").strip()
                    check_case_template(template, prefix, suffix)
                    set_setting(conn, "case_template", template.strip())
                    set_setting(conn, "case_prefix", prefix)
                    set_setting(conn, "case_suffix", suffix)
                if payload.get("vault_path"):
                    Path(payload["vault_path"]).expanduser().mkdir(parents=True, exist_ok=True)
                    set_setting(conn, "vault_path", str(Path(payload["vault_path"]).expanduser()))
                if "providers" in payload:
                    save_list(conn, "providers", payload.get("providers") or [])
                if "officers" in payload:  # NEW-40: an old settings payload with an officers list: the names become contacts
                    fold_officers_into_contacts(conn, payload.get("officers") or [])
                if "titles" in payload:
                    save_titles(conn, payload.get("titles") or [])
                if "agencies" in payload:
                    save_named(conn, "agencies", payload.get("agencies") or [])
                if payload.get("examiner_title"):
                    remember_title(conn, payload.get("examiner_title"))
                conn.commit()
                self.send_json(public_settings(conn))
                return
            if path == "/api/templates":
                raw = payload.get("_raw")
                name = safe_name(payload.get("_filename") or "template.docx")
                if not name.lower().endswith(".docx"):
                    raise ValueError("Choose a Word template.")
                try:
                    with zipfile.ZipFile(BytesIO(raw or b"")) as archive:
                        valid = "word/document.xml" in archive.namelist()
                except zipfile.BadZipFile:
                    valid = False
                if not valid:
                    raise ValueError("That file is not a Word .docx document.")
                folder = templates_folder(conn)
                (folder / name).write_bytes(raw or b"")
                removed = [item for item in json_list(conn, "removed_templates", []) if item != name]
                save_list(conn, "removed_templates", removed)
                conn.commit()
                self.send_json({"ok": True, "templates": list_templates(folder)})
                return
            if path == "/api/templates/delete":
                name = safe_name(payload.get("name") or "")
                folder = templates_folder(conn)
                target = folder / name
                if target.is_file():
                    target.unlink()
                removed = json_list(conn, "removed_templates", [])
                if name and name not in removed:
                    removed.append(name)
                    save_list(conn, "removed_templates", removed)
                    conn.commit()
                self.send_json({"ok": True, "templates": list_templates(folder)})
                return
            if path == "/api/templates/update-official":
                # NEW-36: put the current official templates in the working folder (older copies kept as "(previous ...)").
                from report_engine import update_official_templates
                replaced = update_official_templates(templates_folder(conn))
                self.send_json({"replaced": replaced, "templates": list_templates(templates_folder(conn))})
                return
            if path in ("/api/templates/folder", "/api/templates/move"):
                # NEW-47: "Use this folder" (and "Copy templates there", the old Move) save the folder at once; nothing is moved
                # or deleted. /api/templates/move is kept for an older page and now copies instead of moving the folder.
                self.send_json(use_templates_folder(conn, payload.get("templates_path"), copy_current=path.endswith("/move") or bool(payload.get("copy"))))
                return
            if path == "/api/reports/check-folder":  # NEW-74: Change... in Write report (same check as NEW-61)
                self.send_json({"folder": str(usable_report_folder(payload.get("folder") or ""))})
                return
            if path == "/api/settings/report-folder":  # NEW-61
                self.send_json(set_report_folder(conn, str(payload.get("mode") or ""), payload.get("folder") or ""))
                return
            if path == "/api/vault/move":
                current = vault_root(conn)
                dest = Path(payload.get("vault_path") or "").expanduser()
                if not str(dest):
                    raise ValueError("Choose the new vault folder.")
                dest.parent.mkdir(parents=True, exist_ok=True)
                if current.exists() and current.resolve() != dest.resolve():
                    if dest.exists():
                        raise ValueError("That destination already exists.")
                    shutil.move(str(current), str(dest))
                    # NEW-36: uploaded files keep absolute paths; repoint them to the moved vault (Legal Docs are vault-relative).
                    repoint_files(conn, str(current), str(dest))
                    repoint_files(conn, str(current.resolve()), str(dest))
                    # NEW-61: a custom report folder inside the vault moved with it
                    chosen = setting(conn, "report_folder", "")
                    for old_root in (str(current), str(current.resolve())):
                        base = old_root.rstrip("\\/")
                        if chosen and (chosen == base or chosen.startswith(base + os.sep) or chosen.startswith(base + "/")):
                            set_setting(conn, "report_folder", str(dest).rstrip("\\/") + chosen[len(base):])
                            break
                else:
                    dest.mkdir(parents=True, exist_ok=True)
                set_setting(conn, "vault_path", str(dest))
                set_setting(conn, "vault_name", dest.name)
                conn.commit()
                self.send_json(public_settings(conn))
                return
            folder = re.fullmatch(r"/api/evidence/(\d+)/(open-folder|open-reports)", path)
            if folder:  # NEW-62: the item folder, or where its reports are written
                evidence = conn.execute("SELECT * FROM evidence WHERE id = ?", (int(folder.group(1)),)).fetchone()
                if not evidence:
                    raise NotFound("Evidence item not found.")
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (evidence["case_id"],)).fetchone()
                target = open_location(conn, "item" if folder.group(2) == "open-folder" else "reports", case, evidence)
                self.send_json({"path": str(target)})
                return
            if path.startswith("/api/download"):
                self.send_file(download_target(parse_qs(urlparse(self.path).query).get("name", [""])[0]), download=True)
                return
            self.send_error(404)
        except Exception as exc:
            self.fail(conn, exc)

    def do_PATCH(self):
        if self._locked_path():
            with REQUEST_LOCK:
                return self._do_PATCH()
        return self._do_PATCH()

    def _do_PATCH(self):
        path = urlparse(self.path).path
        reason = self.blocked(write=True)
        if reason:
            self.send_json({"error": reason}, 403)
            return
        try:
            payload = self.body()
        except ValueError:
            self.send_json({"error": "The request body was not valid JSON."}, 400)
            return
        conn = connect()
        try:
            renamed = re.fullmatch(r"/api/files/(\d+)", path)
            if renamed:  # NEW-46: rename a file (Files tab and an item's photos)
                row = conn.execute("SELECT * FROM files WHERE id = ?", (int(renamed.group(1)),)).fetchone()
                if not row:
                    raise NotFound("That file was not found.")
                updated = rename_file(conn, row, str(payload.get("filename") or ""))
                conn.commit()
                self.send_json(updated)
                return
            contact = re.fullmatch(r"/api/contacts/(\d+)", path)
            if contact:
                row = conn.execute("SELECT * FROM officer_contacts WHERE id = ?", (int(contact.group(1)),)).fetchone()
                if not row:
                    raise NotFound("That contact was not found.")
                update_contact(conn, row["id"], _contact_values({**contact_dict(row), **payload}))
                conn.commit()
                self.send_json(contact_dict(conn.execute("SELECT * FROM officer_contacts WHERE id = ?", (row["id"],)).fetchone()))
                return
            tmpl = re.fullmatch(r"/api/case-templates/(\d+)", path)
            if tmpl:
                saved = save_case_template(conn, payload, int(tmpl.group(1)))
                conn.commit()
                self.send_json(saved)
                return
            legal = re.fullmatch(r"/api/legal/(\d+)", path)
            if legal:
                row = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (int(legal.group(1)),)).fetchone()
                if not row:
                    raise NotFound("That legal record was not found.")
                name = (payload.get("record_name") if "record_name" in payload else row["record_name"]) or ""
                name = name.strip()
                if not name:
                    raise ValueError("Enter a record name.")
                if len(name) > 150:
                    raise ValueError("The record name is too long (150 characters at most).")
                record_type = payload.get("record_type") or row["record_type"]
                check_choice("Record type", record_type, list(LEGAL_TYPES))
                record_date = (parse_date(payload.get("record_date")) or "") if "record_date" in payload else (row["record_date"] or "")
                path_value = row["path"]
                folder_value = row["folder"] or ""
                if row["set_id"] and record_type != row["record_type"]:  # NEW-97: a linked record keeps a set type, one of each
                    others = [r for r in set_members(conn, row["set_id"]) if r["id"] != row["id"]]
                    _check_set_types([*others, {"record_type": record_type, "record_name": name}])
                if record_type != row["record_type"] and row["path"] and not row["set_id"]:
                    old = stored_path(conn, row["path"])
                    if old.is_file():
                        case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
                        future = dict(row); future.update(record_type=record_type, record_name=name, record_date=record_date, folder="")
                        dest = legal_dir(conn, case, _RowView(future))  # NEW-97 layout under Documents
                        dest.mkdir(parents=True, exist_ok=True)
                        moved = unique_target(dest, old.name)
                        shutil.move(str(old), str(moved))
                        path_value = vault_relative(conn, moved)
                        folder_value = "" if record_type == "Subpoena" else dest.name
                        remove_if_empty(old.parent, case_path(conn, case))
                follow = None
                if name != row["record_name"] and record_type == row["record_type"]:
                    follow = legal_rename_plan(conn, row, name)  # NEW-97: the file / folder follows the name (after the confirm)
                conn.execute("SAVEPOINT legal_patch")
                conn.execute("UPDATE legal_docs SET record_name = ?, record_type = ?, record_date = ?, path = ?, filename = ?, folder = ?, updated = ? WHERE id = ?",
                             (name, record_type, record_date, path_value, Path(path_value).name if path_value else row["filename"], folder_value, now(), row["id"]))
                if follow:
                    if payload.get("rename_files") or not follow.get("disk"):
                        try:
                            apply_legal_rename(conn, row, follow)
                        except LegalMoveError:
                            conn.execute("ROLLBACK TO SAVEPOINT legal_patch"); conn.execute("RELEASE SAVEPOINT legal_patch")
                            raise
                    else:
                        log_legal_set({"case": follow["case"]["case_number"], "action": "rename", "record": row["id"], "result": "kept the name on disk (Cancel)"})
                conn.execute("RELEASE SAVEPOINT legal_patch")
                conn.commit()
                self.send_json(legal_dict(conn, conn.execute("SELECT * FROM legal_docs WHERE id = ?", (row["id"],)).fetchone()))
                return
            match = re.fullmatch(r"/api/cases/(\d+)", path)
            if match:
                current = conn.execute("SELECT * FROM cases WHERE id = ?", (int(match.group(1)),)).fetchone()
                if not current:
                    raise NotFound("Case not found.")
                # NEW-39: only the case form (contact_sync) links/creates officer contacts; other edits such as Close case leave them alone.
                saved = save_case(conn, {**dict(current), **payload}, int(match.group(1)), contacts=bool(payload.get("contact_sync")))
                conn.commit()
                self.send_json(saved)
                return
            planned = re.fullmatch(r"/api/evidence/(\d+)/folder-plan", path)
            if planned:  # NEW-96: the confirm prompt asks this before Save
                self.send_json(planned_item_folder(conn, int(planned.group(1)), payload))
                return
            match = re.fullmatch(r"/api/evidence/(\d+)", path)
            if match:
                current = conn.execute("SELECT * FROM evidence WHERE id = ?", (int(match.group(1)),)).fetchone()
                if not current:
                    raise NotFound("Evidence item not found.")
                merged = evidence_dict(conn, current)
                for key in ("id", "created", "updated", "status", "acquisitions", "custody", "checklist_json", "exam_json", "effective_volume", "effective_scale", "examiner_role"):
                    merged.pop(key, None)
                merged.update(payload)
                merged["case_id"] = payload.get("case_id") or current["case_id"]
                saved = save_evidence(conn, merged, int(match.group(1)))
                conn.commit()
                self.send_json(saved)
                return
            edited = re.fullmatch(r"/api/custody/(\d+)", path)
            if edited:  # NEW-125: a corrected custody record (reason required; the original is kept)
                lines = edit_custody(conn, int(edited.group(1)), payload)
                conn.commit()
                write_custody_log(lines)
                self.send_json({"ok": True, "edited": len(lines)})
                return
            match = re.fullmatch(r"/api/passcodes/(\d+)", path)
            if match:  # NEW-105
                saved = save_passcode(conn, payload, int(match.group(1)))
                conn.commit()
                self.send_json(saved)
                return
            match = re.fullmatch(r"/api/acquisitions/(\d+)", path)
            if match:
                current = conn.execute("SELECT * FROM acquisitions WHERE id = ?", (int(match.group(1)),)).fetchone()
                if not current:
                    raise NotFound("Extraction not found.")
                media_edit = {key: payload[key] for key, _ in MEDIA_FIELDS if key in payload}  # NEW-118: only the boxes sent
                media_from_log = bool(payload.get("media_read"))  # read from a log: fill blanks, keep a different item value
                new_log = clean_log_link(payload) if ("log_file" in payload or "log_source" in payload) else None  # NEW-139: only when sent
                payload = {**dict(current), **payload}
                payload["volume"], payload["scale"] = clean_volume(payload.get("volume"), payload.get("scale"), "Extraction volume")
                conn.execute(
                    """UPDATE acquisitions SET acquire_date=?, software=?, software_version=?, volume=?, scale=?, original_path=?, working_path=?, extraction_type=?, extraction_serial=?
                       WHERE id=?""",
                    (
                        parse_date(payload.get("acquire_date")), payload.get("software") or "", payload.get("software_version") or "",
                        payload.get("volume") or "", payload.get("scale") or "GB", clean_location(payload.get("original_path")),
                        clean_location(payload.get("working_path")), payload.get("extraction_type") or "", payload.get("extraction_serial") or "",
                        int(match.group(1)),
                    ),
                )
                link_media(conn, int(match.group(1)), media_edit, edit=not media_from_log)  # NEW-109 / NEW-118: the item's Hard drive fields
                if new_log is not None:
                    conn.execute("UPDATE acquisitions SET log_file = ?, log_source = ? WHERE id = ?", (*new_log, int(match.group(1))))
                conn.commit()
                self.send_json({"ok": True})
                return
            match = re.fullmatch(r"/api/tasks/(\d+)", path)
            if match:
                task = conn.execute("SELECT * FROM tasks WHERE id = ?", (int(match.group(1)),)).fetchone()
                if not task:
                    raise NotFound("Task not found.")
                title = (payload.get("title") if "title" in payload else task["title"]) or ""
                if not title.strip():
                    raise ValueError("Enter a task.")
                done = (1 if payload.get("done") else 0) if "done" in payload else task["done"]
                # NEW-29: the Submission ID is only changed when sent; unchecking the task keeps it.
                submission = str(payload.get("submission_id") or "").strip() if "submission_id" in payload else (task["submission_id"] or "")
                if len(submission) > 200:
                    raise ValueError("Submission ID is too long (200 characters at most).")
                conn.execute(
                    "UPDATE tasks SET title=?, done=?, submission_id=?, updated=? WHERE id=?",
                    (title.strip(), done, submission, now(), int(match.group(1))),
                )
                conn.commit()
                self.send_json(dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (int(match.group(1)),)).fetchone()))
                return
            self.send_error(404)
        except Exception as exc:
            self.fail(conn, exc)

    def do_DELETE(self):
        if self._locked_path():
            with REQUEST_LOCK:
                return self._do_DELETE()
        return self._do_DELETE()

    def _do_DELETE(self):
        path = urlparse(self.path).path
        reason = self.blocked(write=True)
        if reason:
            self.send_json({"error": reason}, 403)
            return
        conn = connect()
        try:
            contact = re.fullmatch(r"/api/contacts/(\d+)", path)
            if contact:
                # NEW-39: deleting a contact removes it from the type-ahead only; cases keep their officer details.
                row = conn.execute("SELECT * FROM officer_contacts WHERE id = ?", (int(contact.group(1)),)).fetchone()
                if not row:
                    raise NotFound("That contact was not found.")
                conn.execute("UPDATE cases SET officer_contact_id = NULL WHERE officer_contact_id = ?", (row["id"],))
                conn.execute("DELETE FROM officer_contacts WHERE id = ?", (row["id"],))
                conn.commit()
                self.send_json({"ok": True})
                return
            gone = re.fullmatch(r"/api/passcodes/(\d+)", path)
            if gone:  # NEW-105: an entry made on the Passcodes page (item passcodes are changed on the item)
                if not conn.execute("DELETE FROM passcodes WHERE id = ?", (int(gone.group(1)),)).rowcount:
                    raise NotFound("That passcode entry was not found.")
                conn.commit()
                self.send_json({"ok": True})
                return
            tmpl = re.fullmatch(r"/api/case-templates/(\d+)", path)
            if tmpl:
                delete_case_template(conn, int(tmpl.group(1)))
                conn.commit()
                self.send_json({"ok": True})
                return
            legal = re.fullmatch(r"/api/legal/(\d+)", path)
            if legal:
                # NEW-36: removing a legal record deletes the record AND its file (the UI asks first).
                row = conn.execute("SELECT * FROM legal_docs WHERE id = ?", (int(legal.group(1)),)).fetchone()
                if not row:
                    raise NotFound("That legal record was not found.")
                # NEW-97: the other members of its set stay (a set left with one record is dissolved, its file moved back)
                case = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
                set_id = None
                if row["set_id"]:
                    try:
                        set_id = unlink_legal(conn, row["id"], deleting=True)["set_id"]
                    except Exception:
                        conn.rollback()
                        raise
                if row["path"]:
                    target = stored_path(conn, row["path"])
                    if target.is_file():
                        target.unlink()
                        remove_if_empty(target.parent, case_path(conn, case))
                conn.execute("DELETE FROM legal_docs WHERE id = ?", (row["id"],))
                if set_id:
                    drop_empty_set(conn, case, set_id)
                conn.commit()
                self.send_json({"ok": True})
                return
            form = re.fullmatch(r"/api/files/(\d+)", path)
            form_row = conn.execute("SELECT * FROM files WHERE id = ?", (int(form.group(1)),)).fetchone() if form else None
            if form_row is not None and form_row["kind"] == "custody":  # NEW-129: a custody form file (records stay)
                line = delete_custody_form(conn, form_row)
                conn.commit()
                self.send_json({"ok": True, "deleted": line["filename"], "size": line["size"], "sha256": line["sha256"]})
                return
            match = re.fullmatch(r"/api/(cases|evidence|acquisitions|files|tasks)/(\d+)", path)
            if not match:
                self.send_error(404)
                return
            table, item_id = match.group(1), int(match.group(2))
            if not conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (item_id,)).fetchone():
                raise NotFound("That item was not found.")
            if table == "evidence":
                row = conn.execute(
                    "SELECT e.evidence_number, e.case_id, c.case_number FROM evidence e JOIN cases c ON c.id = e.case_id WHERE e.id = ?",
                    (item_id,),
                ).fetchone()
                if row:
                    conn.execute("DELETE FROM tasks WHERE case_id = ? AND title = ?", (row["case_id"], f"Complete {row['evidence_number']} Report"))
                    conn.execute("DELETE FROM files WHERE evidence_id = ?", (item_id,))
                    case_row = conn.execute("SELECT * FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
                    full = conn.execute("SELECT * FROM evidence WHERE id = ?", (item_id,)).fetchone()
                    archive_folder(conn, item_path(conn, case_row, full or row["evidence_number"]))
            if table == "cases":
                row = conn.execute("SELECT * FROM cases WHERE id = ?", (item_id,)).fetchone()
                if row:
                    archive_folder(conn, case_path(conn, row))
            if table == "files":
                row = conn.execute("SELECT path FROM files WHERE id = ?", (item_id,)).fetchone()
                if row and Path(row["path"]).is_file():
                    thumbs.forget(Path(row["path"]), thumb_dir())  # NEW-46: its cached thumbnail goes too
                    Path(row["path"]).unlink()
            conn.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
            conn.commit()
            self.send_json({"ok": True})
        except Exception as exc:
            self.fail(conn, exc)


LAST_SEEN = None
BUSY = False
USE_THREADS = True
IDLE_MINUTES = 15
REQUEST_LOCK = threading.RLock()
# Requests that never touch the database run outside the lock, so a native Browse
# dialog or a heartbeat never waits behind (or blocks) other work.
UPLOAD_CHUNK = 1024 * 1024
# NEW-36: request bodies that are files are streamed to disk instead of read into memory.
STREAMED_UPLOADS = re.compile(r"/api/items-import/preview|/api/files|/api/evidence/\d+/photos|/api/legal/\d+/file|/api/artifacts/scan-file|/api/cellebrite/scan-file")
UNLOCKED_PATHS = {"/api/page-closed", "/api/heartbeat", "/api/window-state", "/api/browse", "/api/browse-vault", "/api/shutdown", "/", "/index.html", "/api/logo"}


def note_page():
    global LAST_SEEN
    LAST_SEEN = time.time()


# ---- NEW-36: closing the window quits the desk ----
# The desk opens in its own Chrome/Edge app window (a new browser process: --app=URL with a dedicated profile under
# the data folder). When that process ends - the examiner closed the window - the server quits too. Without Chrome
# or Edge the default browser is used and the page reports its own closing (pagehide beacon); the server quits when
# no page has checked in for CLOSE_GRACE seconds after that, and the 15-minute idle limit stays as the last resort.
APP_WINDOW: dict = {"proc": None, "mode": "", "browser": ""}
PAGE_CLOSED_AT = 0.0
CLOSE_GRACE = 120
HANDOFF_SECONDS = 5


def find_app_browser() -> str:
    """Chrome or Edge, for an app window. DFR_APP_BROWSER overrides (a path, or 'none' to force the fallback)."""
    forced = os.environ.get("DFR_APP_BROWSER", "").strip()
    if forced:
        return "" if forced.lower() == "none" else (forced if Path(forced).is_file() else shutil.which(forced) or "")
    if sys.platform == "win32":
        found = []
        try:
            import winreg
            for exe in ("chrome.exe", "msedge.exe"):
                for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                    try:
                        with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as key:
                            found.append(winreg.QueryValue(key, None))
                    except OSError:
                        continue
        except ImportError:
            pass
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("LOCALAPPDATA", "")):
            if base:
                found.append(str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"))
                found.append(str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
        for candidate in found:
            candidate = (candidate or "").strip().strip('"')
            if candidate and Path(candidate).is_file():
                return candidate
        return ""
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge"):
        path = shutil.which(name)
        if path:
            return path
    return ""


def open_app_window(url: str) -> bool:
    """Start the desk's own app window. Returns False when no Chrome/Edge could be started (caller falls back)."""
    browser = find_app_browser()
    if not browser:
        return False
    profile = DATA / "app-window"
    profile.mkdir(parents=True, exist_ok=True)
    args = [browser, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            "--disable-features=Translate", *window_state.launch_args(DATA)]   # NEW-77: the size / place it had last time
    try:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    except OSError:
        return False
    APP_WINDOW.update(proc=proc, mode="app", browser=browser)
    threading.Thread(target=watch_app_window, args=(proc, time.time()), daemon=True).start()
    return True


def watch_app_window(proc, started: float):
    proc.wait()
    if time.time() - started < HANDOFF_SECONDS:
        # The browser handed the window to a process that was already running with this profile (or failed to
        # open one); there is no process to watch, so the page's own close report and the idle limit take over.
        APP_WINDOW.update(proc=None, mode="heartbeat")
        print("The app window was handed to another browser process; the desk will quit when its page closes.")
        return
    print("The desk window was closed. Quitting.")
    clean_exit(0)


def close_app_window():
    proc = APP_WINDOW.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass


def note_page_closed():
    global PAGE_CLOSED_AT
    if APP_WINDOW.get("mode") != "app":  # an app window is watched through its process instead
        PAGE_CLOSED_AT = time.time()


def clean_exit(code: int = 0):
    """NEW-30: finish the request in progress, close the database (writes the -wal back), remove the pid file, exit."""
    close_app_window()  # NEW-36: Quit also closes the desk's own app window
    stop_auto_backup_thread()
    got = REQUEST_LOCK.acquire(timeout=15)
    try:
        shutdown_synced_list()  # NEW-111: the synced Excel evidence list (never blocks closing)
        shutdown_auto_backup()  # NEW-88: last snapshot of the current data, if it has changed
        close_db()
    except Exception:
        pass
    PID_PATH.unlink(missing_ok=True)
    os._exit(code)


def stop_process(delay: float = 0.3):
    def halt():
        time.sleep(delay)
        clean_exit(0)
    threading.Thread(target=halt, daemon=True).start()


def watch_page():
    last_check = time.time()
    while True:
        time.sleep(3)
        now = time.time()
        if now - last_check > 30:
            note_page()
        last_check = now
        if BUSY:
            note_page()
            continue
        if idle_exit_due(now):
            clean_exit(0)


def idle_exit_due(now: float) -> bool:
    """No page for IDLE_MINUTES, or (NEW-36 fallback) the page said it was closing and none has checked in since,
    for CLOSE_GRACE seconds. --idle-minutes 0 turns both off."""
    if not IDLE_MINUTES:
        return False
    if LAST_SEEN and now - LAST_SEEN > IDLE_MINUTES * 60:
        return True
    return bool(PAGE_CLOSED_AT) and LAST_SEEN <= PAGE_CLOSED_AT and now - PAGE_CLOSED_AT > CLOSE_GRACE


def write_crash(title: str) -> Path:
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / "crash.log"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"\n---- {datetime.now().isoformat(sep=' ')} {title} ----\n")
        traceback.print_exc(file=handle)
    return path


def option_value(name: str, default: int) -> int:
    if name in sys.argv:
        index = sys.argv.index(name)
        try:
            return int(sys.argv[index + 1])
        except (IndexError, ValueError):
            raise SystemExit(f"{name} needs a whole number, for example {name} {default}")
    return default


def running_desk(port: int) -> str:
    """The session token of a DFR Manager already answering on this port, or ''."""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/", timeout=3) as resp:
            page = resp.read().decode("utf-8", "replace")
    except Exception:
        return ""
    found = re.search(r'name="dfr-token" content="([^"]+)"', page)
    return found.group(1) if found and APP_NAME in page else ""


def stop_running(port: int) -> bool:
    token = running_desk(port)
    if not token:
        return False
    request = urllib.request.Request(f"http://{HOST}:{port}/api/shutdown", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "X-DFR-Token": token})
    try:
        urllib.request.urlopen(request, timeout=5).read()
    except Exception:
        pass
    return True


def show_message(text: str):
    print(text)
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, APP_TITLE, 0x40)
        except Exception:
            pass


def main():
    global PORT, IDLE_MINUTES, STARTUP_ERROR
    PORT = option_value("--port", PORT)
    IDLE_MINUTES = option_value("--idle-minutes", IDLE_MINUTES)
    if "--stop" in sys.argv:  # stop.bat: a clean Quit of the running desk
        print("Stopped the running desk." if stop_running(PORT) else "No desk is running on this port.")
        return
    if "--version" in sys.argv:
        print(f"{APP_TITLE} (data schema {SCHEMA_VERSION})")
        return
    if running_desk(PORT):  # second launch: show the desk that is already open
        if "--no-browser" not in sys.argv:
            # NEW-36: bring up the running desk in an app window of its own profile (no new server is started).
            browser = find_app_browser() if "--browser-tab" not in sys.argv else ""
            if browser:
                subprocess.Popen([browser, f"--app=http://{HOST}:{PORT}", f"--user-data-dir={DATA / 'app-window'}", "--no-first-run",
                                  *window_state.launch_args(DATA)],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                webbrowser.open(f"http://{HOST}:{PORT}")
        print(f"{APP_NAME} is already running at http://{HOST}:{PORT}")
        return
    try:
        folder, kind = prepare_data_dir()
        print(f"Data folder: {folder} ({kind})")
    except Exception:
        path = write_crash("data folder")
        show_message(f"{APP_TITLE} could not prepare its data folder. Nothing was changed. Details: {path}")
        raise
    if "--check" not in sys.argv:
        startup_auto_backup()  # NEW-88: previous state, before connect() may migrate
    try:
        connect()
    except (upgrade.NewerDatabase, upgrade.MigrationFailed) as exc:
        STARTUP_ERROR = str(exc)
        write_crash("upgrade")
        if "--check" in sys.argv:
            print(STARTUP_ERROR)
            raise SystemExit(1)
        show_message(STARTUP_ERROR)
    except Exception:
        path = write_crash("startup")
        print(f"{APP_TITLE} could not start. The error was written to {path}")
        raise
    try:
        probe = (ThreadingHTTPServer if USE_THREADS else HTTPServer)((HOST, PORT), Handler)
    except Exception:
        path = write_crash("startup")
        show_message(f"{APP_TITLE} could not start (port {PORT} is busy?). Details: {path}")
        raise
    if not custody_pdf_ready():
        print("Note: " + REPORTLAB_MISSING)
    if "--check" in sys.argv:
        probe.server_close()
        print(f"Startup check passed. Desk will use http://{HOST}:{PORT}")
        return
    if not STARTUP_ERROR:
        with REQUEST_LOCK:
            run_startup_cleanup(connect())  # NEW-59: once, thumbnail copies made by 1.0.11 are moved aside
    PID_PATH.write_text(str(os.getpid()))
    url = f"http://{HOST}:{PORT}"
    print(f"{APP_TITLE} is running at {url}")
    if IDLE_MINUTES:
        print(f"Quit, or close the desk page for {IDLE_MINUTES} minutes, and this process will exit.")
    else:
        print("Idle exit is off (--idle-minutes 0). Use Quit or stop.bat to stop the desk.")
    threading.Thread(target=watch_page, daemon=True).start()
    if not STARTUP_ERROR:
        start_auto_backup_thread()  # NEW-88: periodic backups while the desk is running
    if "--no-browser" not in sys.argv:
        # NEW-36: the desk's own app window; closing it quits the desk. Default browser only when no Chrome/Edge.
        if not ("--browser-tab" not in sys.argv and open_app_window(url)):
            APP_WINDOW["mode"] = "browser"
            webbrowser.open(url)
            print(f"Opened in the default browser. Closing the desk page quits the desk after {CLOSE_GRACE} seconds.")
    try:
        probe.serve_forever()
    except Exception:
        write_crash("runtime")
        raise
    finally:
        PID_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        write_crash("exit")
        if "--no-browser" not in sys.argv and "--check" not in sys.argv:
            if getattr(sys, "frozen", False):
                sys.exit(1)
            print("Press Enter to close.")
            try:
                input()
            except EOFError:
                pass
        sys.exit(1)
