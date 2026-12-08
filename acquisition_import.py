"""Read extraction files the same way Digital Forensics Report Writer does."""
from __future__ import annotations

import re
from datetime import datetime
from io import BytesIO
import unicodedata


def extract_pdf_text(raw: bytes) -> str:
    errors = []
    for module_name in ("pypdf", "PyPDF2"):
        try:
            module = __import__(module_name)
            reader = module.PdfReader(BytesIO(raw))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
            if text.strip():
                return text
        except Exception as exc:
            errors.append(f"{module_name}: {exc}")
    if errors:
        raise ValueError("Could not read that PDF. " + "; ".join(errors))
    return ""


def decode_text(raw: bytes) -> str:
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="ignore")
    return raw.decode("utf-8", errors="ignore")


def _date(value: str) -> str:
    text = re.sub(r"\s*\([^)]*\)", "", value or "").strip()
    text = re.sub(r"\s+(UTC|GMT|Z|EDT|EST|CDT|CST|MDT|MST|PDT|PST)\b.*$", "", text, flags=re.I).strip()
    text = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", text, flags=re.I)
    if not text:
        return ""
    iso = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if iso:
        year, month, day = iso.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", text)
    if compact:
        return "-".join(compact.groups())
    formats = (
        "%m/%d/%Y", "%m-%d-%Y", "%m.%d.%Y", "%m/%d/%y", "%m-%d-%y",
        "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y",
        "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y",
        "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%B-%Y",
        "%a %b %d %H:%M:%S %Y", "%A %B %d %H:%M:%S %Y",
        "%a, %b %d, %Y", "%A, %B %d, %Y",
        "%Y%m%d",
    )
    candidates = [text, re.sub(r"\s+", " ", text)]
    for candidate in candidates:
        for pattern in formats:
            try:
                found = datetime.strptime(candidate, pattern)
            except ValueError:
                continue
            if found.year < 100:
                found = found.replace(year=found.year + 2000)
            return found.strftime("%Y-%m-%d")
    named = re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{2,4})", text, re.I)
    if not named:
        named = re.search(r"(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{2,4})", text, re.I)
        if named:
            day, month, year = named.groups()
            named = type("M", (), {"groups": lambda self=None: (month, day, year)})()
    if named:
        months = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
        month, day, year = named.groups()
        year = int(year)
        if year < 100:
            year += 2000
        return f"{year}-{months[month[:3].lower()]:02d}-{int(day):02d}"
    slash = re.search(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", text)
    if slash:
        first, second, year = slash.groups()
        year = int(year)
        if year < 100:
            year += 2000
        month, day = (second, first) if int(first) > 12 else (first, second)
        return f"{year}-{int(month):02d}-{int(day):02d}"
    return ""


def _phone(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return (value or "").strip()


def _capacity(amount: str, unit: str = "GB") -> tuple[str, str]:
    try:
        size = float(str(amount).replace(",", ""))
    except ValueError:
        return "", "GB"
    unit = (unit or "GB").upper()
    if unit.startswith("BYTE"):
        size /= 1024 ** 3
    elif unit.startswith("TB"):
        size *= 1024
    elif unit.startswith("MB"):
        size /= 1024
    elif unit.startswith("KB"):
        size /= 1024 ** 2
    if size <= 0:
        return "", "GB"
    step = 1
    while step < size:
        step *= 2
    if step >= 1024:
        tb = step / 1024
        return (str(int(tb)) if tb == int(tb) else f"{tb:.1f}"), "TB"
    return str(step), "GB"


def _size(amount: str, unit: str = "GB") -> tuple[str, str]:
    """An extraction/file size as reported (no rounding to a drive size)."""
    try:
        size = float(str(amount).replace(",", ""))
    except ValueError:
        return "", "GB"
    unit = (unit or "GB").upper()
    if unit.startswith("BYTE"):
        size /= 1000 ** 3
    elif unit.startswith("KB"):
        size /= 1000 ** 2
    elif unit.startswith("MB"):
        size /= 1000
    elif unit.startswith("TB"):
        return f"{size:.2f}".rstrip("0").rstrip("."), "TB"
    if size <= 0:
        return "", "GB"
    if size >= 1000:
        return f"{size / 1000:.2f}".rstrip("0").rstrip("."), "TB"
    return f"{size:.2f}".rstrip("0").rstrip("."), "GB"


DRIVE_BRANDS = (
    "SanDisk", "Verbatim", "Kingston", "Samsung", "Seagate", "Western Digital", "WDC", "WD", "Toshiba", "Lexar",
    "PNY", "Transcend", "Crucial", "Intel", "HGST", "Hitachi", "Micron", "SK hynix", "ADATA", "Corsair", "Patriot",
    "Sony", "LaCie", "Silicon Power", "Integral", "Maxtor", "Fujitsu", "Lenovo", "Dell", "HP", "Apple", "Netac", "Teamgroup",
)


def split_brand(text: str) -> tuple[str, str]:
    """('Verbatim', 'STORE N GO') from 'Verbatim STORE N GO USB Device'."""
    value = re.sub(r"\s+(USB|SCSI|ATA)\s+Device\s*$", "", (text or "").strip(), flags=re.I).strip()
    for brand in DRIVE_BRANDS:
        if re.match(rf"{re.escape(brand)}\b", value, re.I):
            return brand, value[len(brand):].strip(" -_")
    return "", value


def _manufacturer(model: str) -> str:
    text = (model or "").lower()
    names = (
        ("Apple", ("iphone", "ipad", "ipod")),
        ("Samsung", ("samsung", "galaxy", "sm-", "gt-")),
        ("Google", ("google", "pixel", "nexus")),
        ("LG", ("lg", "lm-")),
        ("Motorola", ("motorola", "moto", "xt")),
    )
    for name, keys in names:
        if any(key in text for key in keys):
            return name
    return ""


def parse_graykey_versions(text: str) -> dict:
    result = {}
    version = r"v?(\d+(?:\.\d+)+)"
    flags = re.I | re.S
    for pattern in (
        r"Gray\s*[Kk]ey\s+Software\s*:?\s*OS\s*Version\s*:?\s*" + version,
        r"Gray\s*[Kk]ey\s+Software[\s\S]{0,180}?OS\s*Version\s*:?\s*" + version,
        # Typst Progress Reports: header 'Software Version: OS Version: 1.31.2…' (no 'Graykey Software' prefix).
        r"Software\s+Version\s*:?[\s\S]{0,80}?OS\s*Version\s*:?\s*" + version,
        r"Gray\s*[Kk]ey\s+OS\s*Version\s*:?\s*" + version,
        r"On-device agent started[\s\S]{0,300}?OS\s*Version\s*:?\s*" + version,
    ):
        match = re.search(pattern, text or "", flags)
        if match:
            result["GrayKey_OS"] = match.group(1).strip()
            break
    for pattern in (r"App\s*Bundle\s*:?\s*" + version, r"Gray\s*[Kk]ey\s+Agent\s+Version\s*:?\s*" + version):
        match = re.search(pattern, text or "", flags)
        if match:
            result["GrayKey_App"] = match.group(1).strip()
            break
    if not result.get("GrayKey_OS") and result.get("GrayKey_App"):
        result["GrayKey_OS"] = result["GrayKey_App"]
    return result


def _after_label(text: str, label: str) -> str:
    match = re.search(rf"{label}\s*:?\s+([^\n\r]+)", text or "", re.I)
    return match.group(1).strip() if match else ""


def _line_label(text: str, label: str) -> str:
    match = re.search(rf"(?:^|\n)[ \t]*{label}\s*:?[ \t]+([^\n\r]+)", text or "", re.I)
    return match.group(1).strip() if match else ""


def graykey_device_block(text: str) -> str:
    """NEW-36: the phone's own fields live under 'Target Device Information' (up to the Event Log / Extraction Result
    Summary). The header above it describes the GrayKey unit itself ('Graykey Serial Number', 'Graykey Software:
    OS Version ...'). Lines that name the GrayKey are dropped too, so a report whose text comes out in another order
    (a header split over two lines, columns read separately) cannot hand the unit's serial or OS to the phone."""
    body = text or ""
    start = re.search(_flex_phrase("Target Device Information"), body, re.I)
    if start:
        body = body[start.end():]
        end = re.search(r"\n\s*(?:Event\s+Log|Extraction\s+Result\s+Summary)\b", body, re.I)
        if end:
            body = body[:end.start()]
    lines, skip_next = [], False
    for line in body.splitlines():
        if skip_next and not re.match(r"\s*(Serial\s+Number|Software\s+Version|Model|OS\s+Version)\b", line, re.I):
            skip_next = False
        if re.search(r"Gray\s*key", line, re.I):
            # "Graykey" alone on its line means the next line carries the unit's label ("Graykey\nSerial Number: ...").
            skip_next = bool(re.fullmatch(r"\s*Gray\s*key\s*", line, re.I))
            continue
        if skip_next:
            skip_next = False
            continue
        lines.append(line)
    return "\n".join(lines)


# Labels that must not be taken as a field value (a column-layout next line that is itself a label).
_GRAYKEY_FIELD_LABELS = (
    "Software Version", "Software Ver", "OS Version", "Model", "Device Model", "Marketing Name", "Model Name",
    "Serial Number", "Serial No", "Unique Device ID", "UDID", "Device Name", "Phone Number", "Phone No", "MSISDN",
    "IMEI", r"IMEI\(2\)", "IMEI 2", "Accounts", "Account", "Apple ID", "iCloud Account", "Owner Name",
    "Data Partition Size", "Build Date", "Last Lock State", "Initial Lock State", "Graykey Agent Version",
    "Backup State", "Passcodes", "Unique Chip ID", "ECID", "ESN", "WiFi MAC Address", "Bluetooth MAC Address",
    "Extraction size", "Extraction Size", "Extracted size", "Extraction Type", "SHA256", "MD5", "Keychain",
    "Android Keystore", "Evidence ID", "Examiner Name", "Case Owner", "Graykey Serial Number", "Graykey Software",
    "Report generation time", "Target Device Information", "Event Log", "Extraction Result Summary",
)


def _looks_like_graykey_label(value: str) -> bool:
    text = (value or "").strip()
    if not text or len(text) > 60:
        return False
    return any(re.fullmatch(label, text, re.I) for label in _GRAYKEY_FIELD_LABELS)


def _is_unit_software_value(value: str) -> bool:
    """Header 'Software Version: OS Version … / App Bundle …' describes the GrayKey, not the phone."""
    return bool(re.match(r"(?:OS\s*Version|App\s*Bundle)\s*:", value or "", re.I))


def _clean_device_value(value: str) -> str:
    text = (value or "").strip()
    if not text or _looks_like_graykey_label(text) or _is_unit_software_value(text):
        return ""
    return text


def _device_label(block: str, label: str) -> str:
    """A device field at the start of its line ('Serial Number J2MMTEST792'), or a label alone on a line with the
    value on a later line (column layout, or a blank line in between)."""
    value = _clean_device_value(_line_label(block, label))
    if value:
        return value
    match = re.search(rf"(?:^|\n)[ \t]*{label}\s*:?[ \t]*(?:\n[ \t]*)+([^\n\r]+)", block or "", re.I)
    return _clean_device_value(match.group(1) if match else "")


def _first_device_label(block: str, *labels: str) -> str:
    for label in labels:
        value = _device_label(block, label)
        if value:
            return value
    return ""


def _normalize_graykey_type(raw: str) -> str:
    """Progress Reports say 'Full Filesystem'; the extraction form's list uses 'Full File System'."""
    text = " ".join((raw or "").replace("_", " ").replace("-", " ").split())
    if not text or _looks_like_graykey_label(text):
        return ""
    key = re.sub(r"\s+", " ", text.lower())
    key = re.sub(r"filesystems?\b", "file system", key)
    if key in {"full file system", "full fs", "ffs"}:
        return "Full File System"
    if key in {"partial file system", "partial fs"}:
        return "Partial File System"
    if key == "file system":
        return "File System"
    return text


def _flex_phrase(phrase: str) -> str:
    """Allow typst/PDF letter-spacing ('T ar get De vice Information', 'Softwar e V ersion')."""
    parts = []
    for i, ch in enumerate(phrase):
        if ch.isspace():
            parts.append(r"\s+")
        else:
            parts.append(re.escape(ch))
            if i + 1 < len(phrase) and not phrase[i + 1].isspace():
                parts.append(r"\s*")
    return "".join(parts)


_GRAYKEY_PHRASES = (
    "GrayKey Progress Report", "Graykey Progress Report", "Target Device Information",
    "Extraction Result Summary", "Event Log", "Software Version", "App Bundle",
    "Report generation time", "Serial Number", "Device Name", "Phone Number",
    "Data Partition Size", "Extraction size", "Extracted size", "Graykey Agent Version",
    "GrayKey Agent Version", "Unique Device ID", "Full Filesystem", "Full File System",
    "Partial Filesystem", "Partial File System", "Filesystem extraction complete",
    "OS Version", "On-device agent",
)


def _prepare_graykey_text(text: str) -> str:
    """NFKC so typst ligatures ('ﬀ' in a unit serial, 'ﬁ' in Filesystem) become plain ASCII; then stitch
    known headings and labels that a PDF extractor split with extra spaces."""
    body = unicodedata.normalize("NFKC", text or "")
    for phrase in _GRAYKEY_PHRASES:
        body = re.sub(_flex_phrase(phrase), phrase, body, flags=re.I)
    return body


def _graykey_summary(text: str) -> tuple[str, str]:
    """Extraction type and date from the Extraction Result Summary (NEW-82). The header 'Report generation time'
    and the first Event Log line can be earlier than the extraction (a report opened mid-run, or a job that
    ran past midnight). Typst reports list 'Full Filesystem' as a heading and the date on a 'Completed' line;
    older PyFPDF reports put the type and date on one line."""
    body = text or ""
    start = re.search(_flex_phrase("Extraction Result Summary") + r"|Extraction\s+Results?\s+Summary\b", body, re.I)
    if not start:
        return "", ""
    block = body[start.end():]
    typ = date = ""
    heading = re.search(
        r"(?:^|\n)\s*(Full\s+Files?systems?|Partial\s+Files?systems?|Advanced\s+Logical|"
        r"Files?systems?|Physical|Logical|BFU|AFU|Instant|Partial|FasTrak)\b",
        block, re.I,
    )
    if heading:
        typ = heading.group(1).strip()
        rest = block[heading.end():heading.end() + 400]
        dated = re.search(r"(?:Completed\s+)?(\d{4}-\d{2}-\d{2})\b", rest, re.I)
        if dated:
            date = dated.group(1)
    if not typ:
        match = re.search(
            r"(?:Extraction\s+Type\s*:?[ \t]*)?([A-Za-z][A-Za-z0-9][A-Za-z0-9 /_-]{0,60}?)"
            r"(?:[ \t]+|[ \t]*\n[ \t]*)(\d{4}-\d{2}-\d{2})\b",
            block, re.I,
        )
        if match and not _looks_like_graykey_label(match.group(1)) and match.group(1).strip().lower() != "completed":
            typ, date = match.group(1).strip(), match.group(2)
    if not typ:
        typ = _first_device_label(block, "Extraction Type", "Type")
    return _normalize_graykey_type(typ), date



def _graykey_imei(block: str) -> str:
    """The first IMEI (digits), never the IMEI(2) / IMEI 2 line."""
    match = re.search(r"(?:^|\n)[ \t]*IMEI(?:\s*\(?1\)?)?[ \t:]+([0-9][0-9 \-]{8,})", block or "", re.I)
    if not match:
        match = re.search(r"(?:^|\n)[ \t]*IMEI(?:\s*\(?1\)?)?[ \t:]*(?:\n[ \t]*)+([0-9][0-9 \-]{8,})", block or "", re.I)
    return re.sub(r"\s+", "", match.group(1)) if match else ""


def parse_graykey(text: str) -> dict:
    text = _prepare_graykey_text(text)
    versions = parse_graykey_versions(text)
    block = graykey_device_block(text)
    device = {
        "os_version": _first_device_label(block, "Software Version", "Software Ver", "OS Version"),
        "model": _first_device_label(block, "Model", "Device Model", "Marketing Name", "Model Name"),
        # The phone's serial is the "Serial Number" line under Target Device Information; "Graykey Serial Number"
        # (the unit) is never read (NEW-36).
        "unique_id": _first_device_label(block, "Serial Number", r"Serial No\.?", r"Unique Device ID \(UDID\)", "Unique Device ID", "UDID"),
        "phone_number": _phone(_first_device_label(block, "Phone Number", r"Phone No\.?", "MSISDN", "Telephone")),
        "imei": _graykey_imei(block),
        "display_name": _first_device_label(block, "Device Name"),
        "account": _first_device_label(block, "Accounts", "Apple ID", "iCloud Account", "Account"),
    }
    device["brand"] = _manufacturer(device.get("model") or "")
    extraction, summary_date = _graykey_summary(text)
    started = summary_date
    if not started:
        finished = re.search(r"(\d{4}-\d{2}-\d{2})\s+\d{2}:\d{2}[^\n]*extraction complete", text or "", re.I)
        if finished:
            started = finished.group(1)
    if not started:
        event = re.search(r"Event Log\s*\n(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})", text or "")
        if event:
            started = event.group(1)
    # 'Passcodes User 0: 1234' only — not 'Last Lock State: No Passcode Set'.
    passcode = re.search(r"(?:^|\n)\s*Passcodes?\s*(?:[:\n]\s*)+User\s+\d+\s*:\s*(\S+)", text or "", re.I)
    if not passcode:
        passcode = re.search(r"(?:^|\n)\s*Passcodes?\s+User\s+\d+\s*:\s*(\S+)", text or "", re.I)
    if passcode and passcode.group(1).lower() not in {"user", "none", "n/a"}:
        device["password"] = passcode.group(1).strip()
    # Extraction size, never Data Partition Size (the phone's capacity).
    size = re.search(r"(?<![A-Za-z])Extraction\s+sizes?\s*:?\s*([\d,.]+)\s*(KB|MB|GB|TB)", text or "", re.I)
    if not size:
        size = re.search(r"(?<![A-Za-z])Extracted\s+sizes?\s*:?\s*([\d,.]+)\s*(KB|MB|GB|TB)", text or "", re.I)
    amount, scale = _size(size.group(1), size.group(2)) if size else ("", "GB")
    return {
        "acquisition_size": amount,
        "acquisition_scale": scale,
        "kind": "GrayKey Progress Report",
        "software": "GrayKey",
        # The unit OS (Graykey Software: OS Version / the event-log OS Version) is the version the form already
        # stores; App Bundle / Agent Version is the fallback when that line is missing (unchanged since NEW-36).
        "software_version": versions.get("GrayKey_OS") or versions.get("GrayKey_App") or "",
        "acquire_date": started,
        "extraction_type": extraction,
        "device": {key: value for key, value in device.items() if value},
        "note": "" if text.strip() else "The PDF had no readable text.",
    }


# NEW-63: the examiner-entered case information at the top of a Cellebrite Collection Summary ('System Details' /
# 'Case Information'): Case Identifier, Examiner Name, 'Device Name / Evidence Number', Crime Type, Department, ...
# These are typed in the case-details form, not read from the phone, so no device field may come from them.
CASE_FIELD_LABELS = ("Case Identifier", "Case Number", "Case Name", "Examiner Name", "Examiner", "Device Name / Evidence Number",
                     "Evidence Number", "Device Identifier", "Crime Type", "Department")
_CASE_BLOCK_START = re.compile(r"(?:^|\n)[ \t]*(?:System\s+Details|Case\s+Information|Case\s+Details)[ \t]*(?=\n|$)", re.I)
_CASE_BLOCK_END = re.compile(r"\n[ \t]*(?:Device\s+Details|Device\s+Information|Device\s+identifiers|Extraction\s*:|Extraction\s+Summary)\b", re.I)


def cellebrite_device_text(text: str) -> str:
    """NEW-63: the report text without its case-information block, and without any line whose label is a case field
    (in case the PDF text comes out in another order), so the device's fields are read from the device's own
    sections only."""
    body = text or ""
    start = _CASE_BLOCK_START.search(body)
    if start:
        end = _CASE_BLOCK_END.search(body, start.end())
        body = body[:start.start()] + ("\n" + body[end.start():] if end else "")
    case_line = re.compile(r"^\s*(?:" + "|".join(re.escape(name).replace("\\ ", r"\s+") for name in CASE_FIELD_LABELS) + r")\b", re.I)
    return "\n".join(line for line in body.splitlines() if not case_line.match(line))


def parse_cellebrite_text(text: str) -> dict:
    device_text = cellebrite_device_text(text)

    def label(name: str, source: str | None = None) -> str:
        # NEW-63: the value must not start with '/' or '|': 'Device Name / Evidence Number X' is a longer label, not
        # the Device Name. Device fields are read from device_text (never the case information).
        match = re.search(rf"(?:^|\n)\s*{re.escape(name)}\s*:?\s+(?![/|])([^\n]+)", device_text if source is None else source, re.I)
        return match.group(1).strip() if match else ""

    def bullets(heading: str, stops: list[str]) -> list[str]:
        start = re.search(rf"{heading}\s*\n", device_text, re.I)
        if not start:
            return []
        rest = device_text[start.end():]
        stop = None
        for name in stops:
            found = re.search(rf"\n{re.escape(name)}\b", rest, re.I)
            if found and (stop is None or found.start() < stop):
                stop = found.start()
        block = rest if stop is None else rest[:stop]
        values = [item.strip() for item in re.findall(r"[•\-\*]\s*([^\n•]+)", block) if item.strip()]
        if not values:
            values = [line.strip() for line in block.splitlines() if re.match(r"^\+?\d{10,22}$", line.strip())]
        return values

    quick = bool(re.search(r"Quick View|Device identifiers", text or "", re.I))
    # Device Name as the phone reports it; else its Bluetooth name (also set on the device). Never a case field:
    # with neither, Display Name stays empty (the model is filled in its own field).
    device = {
        "brand": (label("Vendor") or label("Device Vendor") or "").title(),
        "model": label("Marketing Model") or label("Device Model") or label("Model"),
        "unique_id": label("Serial Number") or label("Serial"),
        "os_version": " ".join(part for part in (label("OS Name"), label("OS Version") or label("OS")) if part),
        "display_name": label("Device Name") or label("Bluetooth Name") or label("Device Bluetooth Name"),
        "password": label("Passcode"),
        "account": label("Email"),
    }
    imeis = bullets("IMEIs", ["Carrier", "IMSIs", "ICCIDs"])
    device["imei"] = (imeis[0] if imeis else "") or label("IMEI")
    carriers = bullets("Carrier", ["IMSIs", "ICCIDs", "Encryption Type"])
    device["carrier"] = ", ".join(carriers) or label("Carrier")
    iccids = bullets("ICCIDs", ["Encryption Type", "Battery Level", "Device State"])
    device["iccid"] = ", ".join(iccids) or label("ICCID")
    phones = bullets("Phone Number", ["Email", "Device Name", "Accounts"])
    device["phone_number"] = _phone((phones[0] if phones else "") or label("Telephone Number") or label("Phone Number"))
    account = re.search(r"Google account\s+(\S+@\S+)", device_text, re.I)
    if account:
        device["account"] = account.group(1).strip()
    size = re.search(r"File size\s*:?\s*([\d,.]+)\s*(KB|MB|GB|TB)", text or "", re.I)
    amount, scale = _size(size.group(1), size.group(2)) if size else ("", "GB")
    started = _date(label("Extraction Start Time", text or "") or label("Report Creation Timestamp", text or ""))
    if not started and quick:
        # A Quick View has its date/time on the line under the device title.
        for line in (text or "").splitlines()[:4]:
            if re.match(r"^\s*\d{1,2}/\d{1,2}/\d{2,4}\b", line):
                started = _date(line.split()[0])
                break
    return {
        "kind": "Cellebrite Quick View" if quick else "Cellebrite PDF",
        "software": "Cellebrite",
        "software_version": label("Application Version", text or "") or label("UFED Version", text or ""),
        "acquire_date": started,
        "extraction_type": label("Extraction Method", text or "") or label("Extraction Type", text or ""),
        "acquisition_size": amount,
        "acquisition_scale": scale,
        "device": {key: value for key, value in device.items() if value},
    }


def parse_ufd(text: str) -> dict:
    values = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    device = {
        "brand": values.get("Vendor") or "",
        "model": values.get("Model") or "",
        "os_version": values.get("OS") or "",
    }
    date = values.get("Date") or ""
    parts = date.split()
    parsed_date = ""
    if parts:
        day_month_year = parts[0].split("/")
        if len(day_month_year) == 3:
            day, month, year = day_month_year
            parsed_date = f"{year}-{int(month):02d}-{int(day):02d}"
    return {
        "kind": "Cellebrite UFD",
        "software": values.get("AcquisitionTool") or "Cellebrite",
        "software_version": values.get("InternalBuild") or "",
        "acquire_date": parsed_date or _date(date),
        "extraction_type": values.get("ExtractionType") or "",
        "device": {key: value for key, value in device.items() if value},
    }


_TX1_HEADER = re.compile(r"^-{4,}\s*(.*?)\s*-{4,}\s*$", re.M)


def tx1_sections(body: str) -> dict:
    """NEW-70: a TX1 log is a run of '----Title----' header lines; each section is the text up to the next header.
    {'Start of TX1 Log Entry': task, dates, examiner, case, Imager App / Ver, 'Source Disk': ...}."""
    sections, start, title = {}, 0, ""
    for match in _TX1_HEADER.finditer(body):
        sections.setdefault(title, body[start:match.start()])
        title, start = match.group(1).strip(), match.end()
    sections.setdefault(title, body[start:])
    return sections


def tx1_value(text: str, name: str) -> str:
    """NEW-70: the value of 'Name: value' as a whole line (only the line's own label, so 'Serial number' is not
    'USB Serial number'). TX1 puts some values (Case ID, Case Notes) on the next, indented line(s)."""
    lines = (text or "").splitlines()
    for index, line in enumerate(lines):
        match = re.match(rf"^\s*{re.escape(name)}\s*:\s*(.*?)\s*$", line, re.I)
        if not match:
            continue
        if match.group(1):
            return match.group(1)
        indent = len(line) - len(line.lstrip())
        more = []
        for following in lines[index + 1:]:
            if not following.strip() or len(following) - len(following.lstrip()) <= indent:
                break
            more.append(following.strip())
        return " ".join(more)
    return ""


def tx1_hash(value: str) -> str:
    """TX1 prints hashes in groups of four ('9caf dfdf ...'): the hash without the spaces, lower case."""
    return re.sub(r"\s+", "", value or "").lower()


def tx1_destination(location: str, folder: str) -> str:
    r"""The image folder as Windows sees it: Location '\\server\share' + Folder '/Extractions/2026/.../'."""
    location = (location or "").strip().rstrip("\\/")
    parts = [part for part in re.split(r"[\\/]+", (folder or "").strip()) if part]
    if not location and not parts:
        return ""
    if not location:
        return "\\".join(parts)
    return "\\".join([location] + parts)


def parse_tx1(body: str) -> dict:
    """NEW-70: a Tableau TX1 log (Task / Status / Created ... Imager App: TX1 / Imager Ver: 25.4.0 / TX1 S/N, then the
    Source Disk, Imaging, Image Destination and Duplication Results sections). Every value is read from its own section
    and line, as the old DFR Report Writer did (pc_full_exam.py: 'Imager Ver:' -> TX1_OS, device fields only from the
    Source Disk section)."""
    sections = tx1_sections(body)
    head = "\n".join(text for title, text in sections.items() if title == "" or title.casefold().startswith("start of"))
    source = next((text for title, text in sections.items() if title.casefold() == "source disk"), "")
    destination = next((text for title, text in sections.items() if title.casefold() == "image destination"), "")
    results = next((text for title, text in sections.items() if title.casefold() == "duplication results"), "")
    # 'Imager Ver' is the TX1 software (firmware) version; 'Firmware revision' in Source Disk is the disk's own.
    version = tx1_value(head, "Imager Ver") or tx1_value(head, "Software Version")
    amount, scale = "", "GB"
    capacity = re.match(r"([\d,]+)", tx1_value(source, "Capacity in bytes"))
    if capacity:
        amount, scale = _capacity(capacity.group(1), "bytes")
    model = tx1_value(source, "Model")
    hashes = {
        "acquisition_md5": tx1_hash(tx1_value(results, "Acquisition Md5")),
        "acquisition_sha1": tx1_hash(tx1_value(results, "Acquisition Sha1")),
        "verification_md5": tx1_hash(tx1_value(destination, "Verification Md5")),
        "verification_sha1": tx1_hash(tx1_value(destination, "Verification Sha1")),
    }
    return {
        "kind": "TX1",
        "software": "TX1",
        "software_version": version,
        "acquire_date": _date(tx1_value(head, "Created") or tx1_value(head, "Started")),
        "acquisition_size": amount,
        "acquisition_scale": scale,
        "extraction_type": tx1_value(head, "Task") or "Disk Duplication",
        "extraction_serial": tx1_value(head, "TX1 S/N"),
        "original_path": tx1_destination(tx1_value(destination, "Location"), tx1_value(destination, "Folder")),
        "case_id": tx1_value(head, "Case ID"),
        "case_notes": tx1_value(head, "Case Notes"),
        "examiner": tx1_value(head, "Examiner"),
        "hashes": {key: value for key, value in hashes.items() if value},
        "verification": tx1_value(destination, "Verification Status"),
        "device": {key: value for key, value in {
            "model": model,
            "unique_id": tx1_value(source, "Serial number"),
            "size_text": amount,
            "size_scale": scale,
        }.items() if value},
    }


def parse_computer_log(text: str) -> dict:
    body = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if "TX1 Log Entry" in body:
        return parse_tx1(body)  # NEW-70
    if "FTK" in body and "Imager" in body:
        software, version_label = "FTK Imager", r"FTK(?:®)?\s+Imager\s+([\d.]+)"
    elif "X-Ways Forensics" in body:
        software, version_label = "X-Ways", r"X-Ways Forensics\s+([\d.]+(?:\s+SR-\d+)?)"
    elif re.search(r"Digital Collector Version\s*:", body, re.I):
        software, version_label = "Digital Collector", r"Digital Collector Version\s*:\s*(.+)"
    else:
        raise ValueError("That file is not a GrayKey PDF, Cellebrite PDF or UFD, or a TX1, FTK, X-Ways, or Digital Collector log.")
    version = re.search(version_label, body, re.I)
    def label(name: str) -> str:
        match = re.search(rf"{re.escape(name)}\s*:\s*(.+)", body, re.I)
        return match.group(1).strip() if match else ""
    amount, scale = "", "GB"
    tx1_serial = ""
    if software == "Digital Collector":
        # The disk's capacity is the unindented line; the indented ones belong to partitions.
        cap = re.search(r"^Capacity\s*:\s*([\d,]+(?:\.\d+)?)\s*(KB|MB|GB|TB|bytes?)?", body, re.I | re.M)
    else:
        cap = re.search(r"(?:Source data size|Capacity|Drive Capacity|Size)\s*:\s*([\d,]+(?:\.\d+)?)\s*(KB|MB|GB|TB|bytes?)?", body, re.I)
    if cap:
        amount, scale = _capacity(cap.group(1), cap.group(2) or "GB")
    if software == "TX1":
        source = ""
        sections = re.split(r"-{4,}", body)
        for section in sections:
            if "Source Disk" in section:
                source = section
                break
        model = re.search(r"Model:\s*(.+)", source or body, re.I)
        serial = re.search(r"Serial number:\s*(.+)", source or body, re.I)
        device_model = model.group(1).strip() if model else label("Model")
        device_serial = serial.group(1).strip() if serial else label("Serial Number")
        extraction = label("Task") or "Disk Duplication"
        started = label("Created")
        tx1_serial = label("TX1 S/N")
    elif software == "FTK Imager":
        device_model = label("Drive Model")
        device_serial = label("Drive Serial Number")
        description = label("Unique description")
        if re.search(r"reader|kiosk|card\s*adapter|multi-?card", device_model, re.I):
            # The "drive" is the card reader; the card itself is named in Unique description.
            device_model = description
            device_serial = ""
        extraction = "Disk Imaging"
        started = label("Acquisition started")
    else:
        device_model = label("Drive Model") or label("Model")
        device_serial = label("Drive Serial Number") or label("Serial Number")
        extraction = label("Image type") or ("Disk Imaging" if software == "Digital Collector" else label("Format"))
        started = label("Acquisition started") or label("Acquisition Start Time") or label("Created")
    brand = label("Drive Make") or label("Make")
    if not brand and software in ("FTK Imager", "Digital Collector", "X-Ways"):
        brand, device_model = split_brand(device_model)
    return {
        "kind": software,
        "software": software,
        "software_version": version.group(1).strip() if version else "",
        "acquire_date": _date(started or body.splitlines()[0]),
        "acquisition_size": amount,
        "acquisition_scale": scale,
        "extraction_type": extraction,
        "extraction_serial": tx1_serial if software == "TX1" else "",
        "device": {key: value for key, value in {
            "model": device_model,
            "unique_id": device_serial,
            "brand": brand,
            "size_text": amount,
            "size_scale": scale,
        }.items() if value},
    }


MEDIA_LOG_SOFTWARE = ("TX1", "FTK Imager", "X-Ways", "Digital Collector")  # NEW-109
LOG_TEXT_LIMIT = 200_000  # NEW-139: characters of a linked imaging log pasted into the report (a log is normally a few KB)


def log_text(text: str) -> str:
    """NEW-139 (1.0.32): an imaging log as it is pasted into the report's IMAGE ACQUISITION LOG: no byte-order mark,
    Windows / old Mac line ends made plain line breaks, trailing spaces and blank lines at the ends dropped, the lines
    themselves (and their indentation) kept as they are. Control characters other than tab are removed (Word cannot
    hold them). A very long log is cut at LOG_TEXT_LIMIT with a note."""
    body = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    body = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", body)
    lines = [line.rstrip() for line in body.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    body = "\n".join(lines)
    if len(body) > LOG_TEXT_LIMIT:
        body = body[:LOG_TEXT_LIMIT].rsplit("\n", 1)[0] + "\n[Log shortened: the full log is longer than DFR Manager keeps for the report.]"
    return body


def parse_extraction(filename: str, raw: bytes) -> dict:
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        text = extract_pdf_text(raw)
        if not text.strip():
            raise ValueError("That PDF has no readable text. GrayKey Progress Reports need a text layer.")
        parsed = parse_graykey(text) if re.search(r"Gray\s*[Kk]ey", text, re.I) else parse_cellebrite_text(text)
    elif name.endswith(".ufd"):
        parsed = parse_ufd(decode_text(raw))
    else:
        parsed = parse_computer_log(decode_text(raw))
        # NEW-139 (1.0.32): an imaging log (TX1, FTK Imager, X-Ways, Digital Collector) is linked to the extraction (its
        # folder and file name) and read again at Write report for the IMAGE ACQUISITION LOG; it is never stored.
        parsed["is_log"] = True
    parsed["filename"] = filename
    device = parsed.get("device") or {}
    amount, scale = parsed.get("acquisition_size") or device.get("size_text") or "", parsed.get("acquisition_scale") or device.get("size_scale") or "GB"
    # NEW-109 (1.0.24): a computer imaging log (TX1, FTK Imager, X-Ways, Digital Collector) names the drive or media
    # that was imaged, not the laptop or desktop it came out of. Its make / model / serial go to the extraction's
    # 'Source media model' / 'Source media serial' and never to the item's device make, model or serial.
    media = {}
    if parsed.get("software") in MEDIA_LOG_SOFTWARE:
        media = {"model": " ".join(part for part in (device.get("brand") or "", device.get("model") or "") if part).strip(),
                 "serial": device.get("unique_id") or ""}
        device = {key: value for key, value in device.items() if key not in ("brand", "model", "unique_id")}
    parsed["media"] = media
    parsed["fields"] = [
        {"label": "Date", "target": "extraction", "id": "acqDate", "value": parsed.get("acquire_date") or ""},
        {"label": "Software", "target": "extraction", "id": "software", "value": parsed.get("software") or ""},
        # NEW-36: named after the tool so it is not mistaken for the phone's OS (the phone's is "OS version" below).
        {"label": "GrayKey version (the unit, not the phone)" if parsed.get("software") == "GrayKey" else f"{parsed.get('software') or 'Software'} version",
         "target": "extraction", "id": "version", "value": parsed.get("software_version") or ""},
        {"label": "Extraction type", "target": "extraction", "id": "extractionType", "value": parsed.get("extraction_type") or ""},
        {"label": "TX1 serial", "target": "extraction", "id": "extractionSerial", "value": parsed.get("extraction_serial") or ""},
        {"label": "Volume", "target": "extraction", "id": "volume", "value": amount},
        {"label": "Scale", "target": "extraction", "id": "scale", "value": scale if amount else ""},
        # NEW-70: where the TX1 wrote the image (Image Destination: Location + Folder).
        {"label": "Original extraction path", "target": "extraction", "id": "original", "value": parsed.get("original_path") or ""},
        {"label": "Source media model", "target": "extraction", "id": "mediaModel", "value": media.get("model") or ""},
        {"label": "Source media serial", "target": "extraction", "id": "mediaSerial", "value": media.get("serial") or ""},
        {"label": "Make", "target": "evidence", "key": "make", "value": device.get("brand") or ""},
        {"label": "Model", "target": "evidence", "key": "model", "value": device.get("model") or ""},
        {"label": "Device serial", "target": "evidence", "key": "serial", "value": device.get("unique_id") or ""},
        {"label": "Phone number", "target": "evidence", "key": "phone_number", "value": device.get("phone_number") or ""},
        {"label": "IMEI", "target": "evidence", "key": "imei", "value": device.get("imei") or ""},
        {"label": "Device OS version", "target": "evidence", "key": "os_version", "value": device.get("os_version") or ""},
        {"label": "Display name", "target": "evidence", "key": "display_name", "value": device.get("display_name") or ""},
        {"label": "Account identifier", "target": "evidence", "key": "account_identifier", "value": device.get("account") or ""},
        {"label": "Carrier", "target": "evidence", "key": "carrier", "value": device.get("carrier") or ""},
        {"label": "ICCID", "target": "evidence", "key": "iccid", "value": device.get("iccid") or ""},
        {"label": "Password", "target": "evidence", "key": "password", "value": device.get("password") or ""},
    ]
    parsed["fields"] = [field for field in parsed["fields"] if field["value"]]
    found = [field["value"] for field in parsed["fields"]]
    if not found:
        parsed["note"] = "The file was recognized, but none of the usual fields were found."
    return parsed
