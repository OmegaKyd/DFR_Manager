"""NEW-76 (1.0.15): Read Cellebrite report.

Reads the artifact types (with item counts and the examiner's tags) from a Cellebrite Physical Analyzer / Reader
report so the Mobile DFR can write a CELLEBRITE DIGITAL REPORT section, the same way Read AXIOM report fills the
AXIOM DIGITAL REPORT section. This is the base reader; it is refined with the user's portable cases.

Formats (detected from the content, not only the file name):
  * .ufdr (a zip): its report.xml (Physical Analyzer "UFDR" / Reader portable case)
  * report.xml / any PA XML report (namespace http://pa.cellebrite.com/report/...)
  * .xlsx: the PA Excel report (one sheet per artifact type; a "Tag" column)
  * .html / .htm: the PA HTML report (summary / contents with counts)
  * .pdf: the PA PDF report (summary with counts). A UFED extraction summary (Collection Summary Report,
    Quick View) or a .ufd has no artifacts: its version and device details are returned with a note.
  * a folder: the portable case / report folder; the best report inside is read (ufdr > xml > xlsx > html > pdf).

Anything else raises CellebriteReportError with a plain message (the page shows it; nothing is changed)."""

from __future__ import annotations

import io
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET


class CellebriteReportError(ValueError):
    """A plain message for the examiner: the file is not a Cellebrite report this version can read."""


SUFFIXES = (".ufdr", ".xml", ".xlsx", ".html", ".htm", ".pdf", ".ufd", ".ufdx", ".zip")
MAX_FOLDER_FILES = 400

# PA model types -> the names the report shows (PA's own category names).
MODEL_NAMES = {
    "Call": "Call Log", "Chat": "Chats", "Contact": "Contacts", "Email": "Emails", "InstantMessage": "Instant Messages",
    "SMS": "SMS Messages", "MMS": "MMS Messages", "Location": "Locations", "Journey": "Journeys", "Note": "Notes",
    "Password": "Passwords", "SearchedItem": "Searched Items", "UserAccount": "User Accounts", "VisitedPage": "Web History",
    "WebBookmark": "Web Bookmarks", "Cookie": "Cookies", "WirelessNetwork": "Wireless Networks", "CalendarEntry": "Calendar",
    "InstalledApplication": "Installed Applications", "DeviceEvent": "Device Events", "ApplicationUsage": "Applications Usage Log",
    "Autofill": "Autofill", "CreditCard": "Credit Cards", "FileDownload": "File Downloads", "Notification": "Notifications",
    "PoweringEvent": "Powering Events", "SocialMediaActivity": "Social Media", "TransferOfFunds": "Transfers of Funds",
    "Recording": "Recordings", "Voicemail": "Voicemails", "DictionaryWord": "Dictionary", "ActivitySensorData": "Activity Sensor Data",
    "CellTower": "Cell Towers", "DeviceConnectivity": "Device Connectivity", "LogEntry": "Logs", "SIMData": "SIM Data",
    "Fingerprint": "Fingerprints", "MobileCard": "Mobile Cards", "PublicTransportation": "Public Transportation",
    "Shopping": "Shopping", "TimelineEvent": "Timeline", "Map": "Maps", "Attachment": "Attachments",
}
FILE_KINDS = {
    "Images": {"jpg", "jpeg", "png", "gif", "heic", "heif", "bmp", "webp", "tif", "tiff"},
    "Videos": {"mp4", "mov", "3gp", "avi", "mkv", "m4v", "wmv"},
    "Audio": {"mp3", "m4a", "aac", "amr", "wav", "ogg", "opus", "caf"},
    "Documents": {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "rtf", "odt"},
}
CATEGORIES = [
    ("Communications", {"Call Log", "Chats", "Contacts", "Emails", "Instant Messages", "SMS Messages", "MMS Messages", "Voicemails", "Recordings", "Attachments"}),
    ("Internet", {"Web History", "Web Bookmarks", "Cookies", "Searched Items", "File Downloads", "Autofill"}),
    ("Locations", {"Locations", "Journeys", "Cell Towers", "Wireless Networks", "Maps", "Public Transportation"}),
    ("Media", {"Images", "Videos", "Audio", "Documents"}),
    ("Accounts & Applications", {"User Accounts", "Passwords", "Installed Applications", "Applications Usage Log", "Social Media", "Credit Cards", "Transfers of Funds", "Shopping", "Notes", "Calendar", "Notifications"}),
    ("Device", {"Device Events", "Powering Events", "Device Connectivity", "Logs", "SIM Data", "Fingerprints", "Activity Sensor Data", "Dictionary", "Timeline", "Mobile Cards"}),
]
# Names as they appear in the PA PDF / HTML / Excel summaries ("Chats (12)", "Call Log 344").
KNOWN_NAMES = sorted(set(MODEL_NAMES.values()) | set(FILE_KINDS) | {
    "Calls", "Messages", "Web Searches", "Applications", "Archives", "Databases", "Text", "Configurations", "Device Locations",
    "Device Users", "Device Notifications", "Wireless Networks", "Bluetooth Devices", "Installed Apps", "Timeline", "Call History"}, key=len, reverse=True)
TAG_NAMES = {"tag", "tags", "tag note", "tag name", "tagged", "bookmark", "bookmarks"}
SKIP_SHEETS = {"summary", "case information", "contents", "report information", "extraction", "extractions", "source extractions", "legend", "index"}

DESCRIPTIONS = {
    "Call Log": "This artifact type contains the incoming, outgoing and missed calls recorded on the device, with the other party, date, time and duration.",
    "Chats": "This artifact type contains conversations from native and third-party messaging applications, with the participants, messages, dates and times.",
    "Contacts": "This artifact type contains the contacts saved on the device and in its applications, with their names, numbers and accounts.",
    "Emails": "This artifact type contains email messages found on the device, with the sender, recipients, subject, dates and content.",
    "Instant Messages": "This artifact type contains instant messages from native and third-party applications, with the parties, dates, times and content.",
    "SMS Messages": "This artifact type contains SMS text messages sent and received by the device, with the other party, date, time and content.",
    "MMS Messages": "This artifact type contains MMS messages sent and received by the device, with their attachments.",
    "Web History": "This artifact type contains the web pages visited using the browsers on the device, with the address, title and visit times.",
    "Searched Items": "This artifact type contains search terms entered into browsers and applications on the device.",
    "Locations": "This artifact type contains location data recorded by the device and its applications, with coordinates, dates and times.",
    "User Accounts": "This artifact type contains the user accounts configured on the device and in its applications.",
    "Installed Applications": "This artifact type contains the applications installed on the device.",
    "Images": "This artifact type contains the picture files found on the device.",
    "Videos": "This artifact type contains the video files found on the device.",
    "Audio": "This artifact type contains the audio files found on the device.",
    "Documents": "This artifact type contains the document files found on the device.",
}
NO_DESCRIPTION = "(DESCRIPTION OF ARTIFACT TYPE)"


# ---------------------------------------------------------------- helpers
def display_name(model_type: str) -> str:
    if model_type in MODEL_NAMES:
        return MODEL_NAMES[model_type]
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", model_type or "").strip()
    return words or "Other"


def category_of(name: str) -> str:
    for category, names in CATEGORIES:
        if name in names:
            return category
    return "Other"


def describe(name: str) -> str:
    return DESCRIPTIONS.get(name, NO_DESCRIPTION)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _split_tags(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[;,|\n]", text or "") if part.strip()]


def _file_kind(name: str) -> str:
    """Last-resort kind from a file name's extension (UFDR / older reports with no type on the file)."""
    ext = (name or "").rsplit(".", 1)[-1].lower() if "." in (name or "") else ""
    for kind, exts in FILE_KINDS.items():
        if ext in exts:
            return kind
    return "Other Files"


# Portable-case files often have truncated or odd extensions; the report's own type is what counts (NEW-76).
IMAGE_FORMATS = {"jpeg", "jpg", "png", "gif", "heic", "heif", "bmp", "webp", "tif", "tiff", "jfif", "raw", "ico"}
VIDEO_FORMATS = {"mp4", "mov", "3gp", "avi", "mkv", "m4v", "wmv", "mpeg", "mpg"}
KIND_FROM_LABEL = {
    "image": "Images", "images": "Images", "picture": "Images", "pictures": "Images", "photo": "Images", "photos": "Images",
    "video": "Videos", "videos": "Videos", "movie": "Videos", "movies": "Videos",
    "audio": "Audio", "sound": "Audio",
    "document": "Documents", "documents": "Documents",
}
# File metadata 'Tags' on a portable case is often just the kind (Image / Video), not an examiner tag.
FILE_KIND_LABELS = set(KIND_FROM_LABEL) | {"file", "files", "other files", "data files"}
ACCOUNT_PACKAGE_DIR = "accountpackage"


def type_label(name: str) -> str:
    """A report type or model name as the page shows it (Chat -> Chats, Images stays Images)."""
    raw = (name or "").strip()
    if not raw:
        return ""
    if raw in MODEL_NAMES:
        return MODEL_NAMES[raw]
    mapped = KIND_FROM_LABEL.get(raw.lower())
    if mapped:
        return mapped
    return display_name(raw)


def _is_file_kind_label(text: str) -> bool:
    return (text or "").strip().lower() in FILE_KIND_LABELS


def examiner_tags(parts) -> list[str]:
    """Tag names the examiner applied, not the file-kind labels Physical Analyzer stores on some files."""
    seen, out = set(), []
    for part in parts or []:
        tag = str(part or "").strip()
        if not tag or _is_file_kind_label(tag) or tag.lower() in seen:
            continue
        seen.add(tag.lower())
        out.append(tag)
    return out


def _split_html_tags(text: str) -> list[str]:
    """HTML tagged-items cells join several tags with ', ' (a tag name itself may contain '/' or parentheses)."""
    parts = [chunk.strip() for chunk in re.split(r"\s*,\s+|[;|\n]", text or "") if chunk.strip()]
    return examiner_tags(parts)


def file_kind_from_report(image_format: str = "", type_hint: str = "", path: str = "", name: str = "") -> str:
    """Kind from the report's own type: imageFormat, a type/kind field, or a files/Image|Video path; extension last."""
    fmt = (image_format or "").strip().lower()
    if fmt in IMAGE_FORMATS or fmt in FILE_KINDS["Images"]:
        return "Images"
    if fmt in VIDEO_FORMATS or fmt in FILE_KINDS["Videos"]:
        return "Videos"
    hint = KIND_FROM_LABEL.get((type_hint or "").strip().lower())
    if hint:
        return hint
    joined = f"{path or ''} {name or ''}".replace("\\", "/")
    if re.search(r"(?:^|/)files/video(?:/|$)", joined, re.I):
        return "Videos"
    if re.search(r"(?:^|/)files/image(?:/|$)", joined, re.I):
        return "Images"
    return _file_kind(name or path)


def _pa_version(pairs) -> str:
    """Physical Analyzer / Reader version, not the report schema (reportVersion 8.5)."""
    fallback = ""
    for key, value in pairs or []:
        found = re.search(r"\d+(?:\.\d+){1,3}", value or "")
        if not found:
            continue
        label = re.sub(r"[\s_]+", " ", key or "").strip().lower()
        if any(token in label for token in (
            "physical analyzer", "ufed pa version", "pa version", "inseyets", "ufed reader", "cellebrite reader",
        )):
            return found.group(0)
        if "projectversion" in label.replace(" ", "") and not fallback:
            fallback = found.group(0)
    return fallback


def _version(text: str) -> str:
    """PA / Reader version from a summary: on the same line, or the digits on the next line after the label."""
    text = text or ""
    match = re.search(
        r"(?:Physical\s+Analyzer|Inseyets[.\s]*PA|Cellebrite\s+Reader|UFED\s+Reader|UFED_PA_Version|PA\s+version)"
        r"[^\d\n]{0,40}(\d+(?:\.\d+){1,3})",
        text, re.I,
    )
    if match:
        return match.group(1)
    match = re.search(
        r"(?:Physical\s+Analyzer|UFED_PA_Version|Inseyets[.\s]*PA)[^\n]*\n\s*(\d+(?:\.\d+){1,3})",
        text, re.I,
    )
    return match.group(1) if match else ""


def new_result(fmt: str, path: str) -> dict:
    return {"format": fmt, "path": path, "version": "", "counts": {}, "tags": {}, "case_info": {}, "device": {},
            "extractions": [], "warnings": []}


def finish(result: dict) -> dict:
    """The page's shape (the same keys Read AXIOM report gives where they mean the same thing)."""
    counts = {name: int(n) for name, n in result["counts"].items() if int(n) > 0 or result["tags"].get(name)}
    tags = {name: {tag: int(n) for tag, n in sorted(found.items())} for name, found in result["tags"].items() if found}
    names = sorted(counts, key=lambda n: ([c for c, _ in CATEGORIES] + ["Other"]).index(category_of(n)) * 1000 + sorted(counts).index(n))
    tagged = [name for name in names if tags.get(name)]
    categories: dict[str, list[str]] = {}
    for name in names:
        categories.setdefault(category_of(name), []).append(name)
    result.update({
        "counts": counts, "tags": tags, "artifacts": names, "categories": categories,
        # Ticked at first: the tagged types (what the examiner marked), or every type when nothing was tagged.
        "matched": tagged or names,
    })
    if not names:
        result["warnings"].append("No artifact types were found in this report.")
    return result


# ---------------------------------------------------------------- XML (report.xml / UFDR)
def parse_report_xml(stream, path: str, fmt: str = "Cellebrite XML report") -> dict:
    """Streams a PA report.xml (it can be very large): counts the models of each decodedData modelType and the
    tagged files by the report's own type, collects examiner tags (bookmarks plus per-file / per-model tags),
    the case information, the source extractions and the Physical Analyzer version."""
    result = new_result(fmt, path)
    stack: list[str] = []
    model_type = ""
    model_depth = -1
    model_id = ""
    model_tags: set[str] = set()
    section = ""
    in_file = False
    file_name = ""
    file_id = ""
    file_image_format = ""
    file_type_hint = ""
    file_local_path = ""
    file_tags: set[str] = set()
    seen_root = False
    meta_versions: list[tuple[str, str]] = []
    entities: list[dict] = []
    bookmarks: list[dict] = []
    in_bookmark = False
    bookmark: dict = {}
    try:
        for event, elem in ET.iterparse(stream, events=("start", "end")):
            name = _local(elem.tag)
            if event == "start":
                if not seen_root:
                    seen_root = True
                    ns = elem.tag[1:].split("}")[0] if elem.tag.startswith("{") else ""
                    if "cellebrite" not in ns.lower() and name.lower() != "project":
                        raise CellebriteReportError("This XML file is not a Cellebrite report (report.xml from Physical Analyzer / Reader).")
                    for key in ("projectVersion", "reportVersion", "version"):
                        if elem.get(key):
                            meta_versions.append((key, elem.get(key)))
                stack.append(name)
                if name == "modelType" and "decodedData" in stack:
                    model_type = elem.get("type") or ""
                elif name == "model" and model_type and model_depth < 0 and len(stack) >= 2 and stack[-2] == "modelType":
                    model_depth = len(stack)
                    model_id = elem.get("id") or ""
                    model_tags = set()
                    for key in ("tags", "tag"):
                        model_tags.update(_split_tags(elem.get(key) or ""))
                elif name == "metadata":
                    section = elem.get("section") or ""
                elif name == "file" and "taggedFiles" in stack and not in_file:
                    in_file = True
                    file_name = elem.get("path") or elem.get("name") or ""
                    file_id = elem.get("id") or ""
                    file_image_format = elem.get("imageFormat") or elem.get("ImageFormat") or ""
                    file_type_hint = ""
                    file_local_path = ""
                    file_tags = set(_split_tags(elem.get("tags") or elem.get("tag") or ""))
                elif name == "entityBookmark" and "entityBookmarks" in stack:
                    in_bookmark = True
                    bookmark = {"type": "", "guid": "", "tags": []}
                continue
            # end
            text = (elem.text or "").strip()
            # Only join children on small metadata/tag fields — never on a Chat/model tree (participant text).
            if name in ("item", "field", "multiField", "value") or name.lower() in ("tag", "tags"):
                joined = "".join(elem.itertext()).strip()
            else:
                joined = text
            if name == "extractionInfo":
                result["extractions"].append({k: elem.get(k) or "" for k in ("name", "type", "deviceName", "fullName") if elem.get(k)})
            elif in_bookmark and name in ("field", "multiField"):
                key = elem.get("name") or ""
                values = [(child.text or "").strip() for child in list(elem) if _local(child.tag) == "value" and (child.text or "").strip()]
                if not values and joined:
                    values = [joined]
                if key == "EntityTypeName" and values:
                    bookmark["type"] = values[0]
                elif key == "EntityGuid" and values:
                    bookmark["guid"] = values[0]
                elif key.lower() in TAG_NAMES:
                    bookmark.setdefault("tags", []).extend(values)
            elif in_bookmark and name == "entityBookmark":
                bookmarks.append(bookmark)
                in_bookmark = False
                bookmark = {}
                elem.clear()
            elif name == "field" and "caseInformation" in stack[:-1]:
                if elem.get("name") and (text or joined):
                    result["case_info"][elem.get("name")] = text or joined
            elif name == "item" and section and not in_file and model_depth < 0 and not in_bookmark:
                key = elem.get("name") or ""
                value = text or joined
                if key and value:
                    if "version" in key.lower() or key.lower().endswith("_version") or "pa_version" in key.lower():
                        meta_versions.append((key, value))
                    if section.lower() in ("device info", "extraction data", "additional fields") and len(result["device"]) < 60:
                        result["device"].setdefault(key, value)
            if model_depth > 0 and len(stack) > model_depth and not in_bookmark:
                if name.lower() in ("tag", "tags") and (text or joined):
                    model_tags.update(_split_tags(text or joined))
                if name == "field" and (elem.get("name") or "").lower() in TAG_NAMES:
                    model_tags.update(_split_tags(joined or text))
            if in_file and name == "item":
                key = (elem.get("name") or "").strip()
                value = text or joined
                if key.lower() in TAG_NAMES and value:
                    file_tags.update(_split_tags(value))
                    if not file_type_hint and KIND_FROM_LABEL.get(value.strip().lower()):
                        file_type_hint = value.strip()
                elif key.lower() == "local path" and value:
                    file_local_path = value
                elif key.lower() == "imageformat" and value:
                    file_image_format = file_image_format or value
            if in_file and name.lower() in ("tag", "tags") and (text or joined):
                file_tags.update(_split_tags(text or joined))
            if name == "model" and len(stack) == model_depth:
                label = display_name(model_type)
                result["counts"][label] = result["counts"].get(label, 0) + 1
                entities.append({"id": model_id, "type": label, "tags": examiner_tags(model_tags)})
                model_depth = -1
                model_id = ""
                elem.clear()
            elif name == "modelType":
                model_type = ""
                elem.clear()
            elif name == "file" and in_file and len(stack) and "taggedFiles" in stack[:-1] and stack.count("file") == 1:
                hint = file_type_hint or next((t for t in file_tags if KIND_FROM_LABEL.get(t.lower())), "")
                kind = file_kind_from_report(file_image_format, hint, file_local_path, file_name)
                result["counts"][kind] = result["counts"].get(kind, 0) + 1
                entities.append({"id": file_id, "type": kind, "tags": examiner_tags(file_tags)})
                in_file = False
                elem.clear()
            elif name == "metadata":
                section = ""
            stack.pop()
    except ET.ParseError as exc:
        if not seen_root:
            raise CellebriteReportError("This file is not a readable Cellebrite XML report.") from None
        result["warnings"].append(f"The XML report ends early or is damaged ({exc}); the counts are from the part that could be read.")
    result["version"] = _pa_version(meta_versions)
    result["meta_versions"] = dict(meta_versions[:12])
    _tally_entity_tags(result, entities, bookmarks)
    return finish(result)


def _tally_entity_tags(result: dict, entities: list, bookmarks: list) -> None:
    """One tag tally per file or model: union of its own examiner tags and any bookmark that points at it."""
    by_id = {rec["id"]: rec for rec in entities if rec.get("id")}
    for rec in entities:
        rec["tags"] = list(rec.get("tags") or [])
    for bookmark in bookmarks:
        guid = bookmark.get("guid") or ""
        tags = examiner_tags(bookmark.get("tags"))
        typ = type_label(bookmark.get("type") or "")
        if guid and guid in by_id:
            rec = by_id[guid]
            rec["tags"] = examiner_tags(list(rec["tags"]) + tags)
        elif typ and tags:
            # A bookmark whose entity was not in this export still contributes its examiner tags.
            for tag in tags:
                found = result["tags"].setdefault(typ, {})
                found[tag] = found.get(tag, 0) + 1
    for rec in entities:
        typ = rec.get("type") or ""
        for tag in examiner_tags(rec.get("tags")):
            found = result["tags"].setdefault(typ, {})
            found[tag] = found.get(tag, 0) + 1


def parse_ufdr(path: Path, display: str) -> dict:
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise CellebriteReportError(f"{display} is not a readable UFDR (it should be a zip with a report.xml inside).") from None
    with archive:
        xmls = [info for info in archive.infolist() if info.filename.lower().endswith(".xml") and not info.is_dir()]
        reports = sorted([i for i in xmls if Path(i.filename).name.lower() == "report.xml"], key=lambda i: i.filename.count("/"))
        if not reports:
            names = [i.filename for i in archive.infolist()][:5]
            raise CellebriteReportError(f"{display} has no report.xml inside, so it is not a UFDR this version can read (found: {', '.join(names) or 'nothing'}).")
        with archive.open(reports[0]) as stream:
            result = parse_report_xml(stream, display, "Cellebrite UFDR")
        result["inner"] = reports[0].filename
        return result


# ---------------------------------------------------------------- text summaries (PDF / HTML)
_COUNT_LINE = None


def _count_line():
    global _COUNT_LINE
    if _COUNT_LINE is None:
        names = "|".join(re.escape(name) for name in KNOWN_NAMES)
        _COUNT_LINE = re.compile(rf"^\s*(?:[•\-\*]\s*)?({names})\s*(?:\(|:|\s)\s*(\d[\d,]*)\s*\)?(?:\s*\((\d[\d,]*)\))?\s*(?:items?)?\s*$", re.I | re.M)
    return _COUNT_LINE


def parse_summary_text(text: str, path: str, fmt: str) -> dict:
    """The summary / contents of a PA PDF or HTML report: lines like 'Chats (12)' or 'Call Log    344 (5)'. The first
    count of each type is used (the summary comes before the item listings). A 'Tags' block lists tag names and counts."""
    result = new_result(fmt, path)
    canon = {name.lower(): name for name in KNOWN_NAMES}
    for match in _count_line().finditer(text or ""):
        name = canon[match.group(1).lower()]
        name = {"Calls": "Call Log", "Call History": "Call Log", "Installed Apps": "Installed Applications"}.get(name, name)
        result["counts"].setdefault(name, int(match.group(2).replace(",", "")))
    block = re.search(r"^\s*Tags?\s*(?:Summary)?\s*$\n(.*?)(?:\n\s*\n\s*\n|\Z)", text or "", re.I | re.M | re.S)
    if block:
        for line in block.group(1).splitlines():
            hit = re.match(r"^\s*(?:[•\-\*]\s*)?(.+?)\s*(?:\(|\s{2,}|:\s*)(\d[\d,]*)\)?\s*$", line)
            if hit:
                result["tags"].setdefault("Tagged Items", {})[hit.group(1).strip()] = int(hit.group(2).replace(",", ""))
        if result["tags"].get("Tagged Items"):
            result["counts"].setdefault("Tagged Items", sum(result["tags"]["Tagged Items"].values()))
            result["warnings"].append("The report lists its tags without their artifact types; they are shown under 'Tagged Items'.")
    result["version"] = _version(text)
    return finish(result)


class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "td", "th"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag in self.BLOCK:
            self.parts.append("\n" if tag not in ("td", "th") else "  ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag in self.BLOCK and tag not in ("td", "th"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(raw: bytes) -> str:
    parser = _Text()
    parser.feed(raw.decode("utf-8", "replace"))
    lines = [re.sub(r"[ \t\xa0]+", " ", line).strip() for line in "".join(parser.parts).splitlines()]
    return "\n".join(lines)


def _looks_cellebrite(text: str) -> bool:
    return bool(re.search(r"cellebrite|physical analyzer|ufed|inseyets", text or "", re.I))


def parse_pdf(path: Path, display: str) -> dict:
    from acquisition_import import extract_pdf_text, parse_cellebrite_text
    try:
        text = extract_pdf_text(path.read_bytes())
    except ValueError as exc:
        if "No module named" in str(exc) and "pypdf:" not in str(exc):
            text = ""          # pypdf read it but found no text; only the old PyPDF2 fallback is missing
        else:
            raise CellebriteReportError(f"{display}: {exc}") from exc
    if not text.strip():
        raise CellebriteReportError(f"{display} has no readable text (a scanned PDF?). Use the report's UFDR, XML or Excel export instead.")
    if not _looks_cellebrite(text) and not re.search(r"Device identifiers|Extraction Summary", text, re.I):
        raise CellebriteReportError(f"{display} does not look like a Cellebrite report.")
    if re.search(r"Collection Summary Report|Device identifiers|Quick View", text, re.I) and not _count_line().search(text):
        info = parse_cellebrite_text(text)
        result = new_result("Cellebrite extraction summary", display)
        result["device"] = info.get("device") or {}
        result["extraction_version"] = info.get("software_version") or ""
        result["warnings"].append("This is a UFED extraction summary, not a Physical Analyzer / Reader report: it has the device "
                                  "and extraction details but no artifacts. Read it with Add extraction > Import, and read the "
                                  "processed report (UFDR, XML, Excel, HTML or PDF from Physical Analyzer) here.")
        return finish(result)
    return parse_summary_text(text, display, "Cellebrite PDF report")


class _TaggedItemTables(HTMLParser):
    """Top-level tables only: Type and Tags from each tagged-items summary table, never nested detail cells."""

    def __init__(self):
        super().__init__()
        self.tables: list[list[list[tuple[str, str]]]] = []
        self.table_depth = 0
        self._table: list | None = None
        self._row: list | None = None
        self._cell: list | None = None
        self._cell_tag = ""
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag == "table":
            self.table_depth += 1
            if self.table_depth == 1:
                self._table = []
                self._row = None
                self._cell = None
        elif self.table_depth == 1 and tag == "tr":
            self._row = []
        elif self.table_depth == 1 and tag in ("td", "th") and self._row is not None:
            self._cell = []
            self._cell_tag = tag

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if self.table_depth == 1 and tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append((self._cell_tag, re.sub(r"[ \t]*[\n\r]+[ \t]*", " ", "".join(self._cell)).strip()))
            self._cell = None
        elif self.table_depth == 1 and tag == "tr" and self._row is not None:
            if self._row:
                self._table.append(self._row)
            self._row = None
        elif tag == "table" and self.table_depth:
            if self.table_depth == 1 and self._table:
                self.tables.append(self._table)
            self.table_depth -= 1
            if self.table_depth == 0:
                self._table = None

    def handle_data(self, data):
        if not self.skip and self._cell is not None and self.table_depth == 1:
            self._cell.append(data)


def _html_tagged_item_tags(raw: bytes) -> dict:
    """Examiner tags from each portable-case tagged-items table (Type + Tags columns only)."""
    parser = _TaggedItemTables()
    parser.feed(raw.decode("utf-8", "replace"))
    tags: dict[str, dict[str, int]] = {}
    for table in parser.tables:
        if not table:
            continue
        headers = [text.lower() for _, text in table[0]]
        if any(h in ("included in report", "total") for h in headers):
            continue
        try:
            i_type = next(i for i, header in enumerate(headers) if header == "type")
            i_tags = next(i for i, header in enumerate(headers) if header == "tags")
        except StopIteration:
            continue
        for row in table[1:]:
            cells = [text for _, text in row]
            if i_type >= len(cells) or i_tags >= len(cells):
                continue
            typ = type_label(cells[i_type])
            if not typ:
                continue
            for tag in _split_html_tags(cells[i_tags]):
                found = tags.setdefault(typ, {})
                found[tag] = found.get(tag, 0) + 1
    return tags


def parse_html(path: Path, display: str) -> dict:
    raw = path.read_bytes()
    text = html_text(raw)
    if not _looks_cellebrite(text) and not _looks_cellebrite(raw[:20000].decode("utf-8", "replace")):
        raise CellebriteReportError(f"{display} does not look like a Cellebrite report (no Cellebrite / Physical Analyzer name in it).")
    result = parse_summary_text(text, display, "Cellebrite HTML report")
    typed = _html_tagged_item_tags(raw)
    if typed:
        result["tags"] = typed
        result["warnings"] = [w for w in result.get("warnings") or [] if "without their artifact types" not in w]
        if "Tagged Items" in result.get("counts", {}) and "Tagged Items" not in typed:
            result["counts"].pop("Tagged Items", None)
        return finish(result)
    return result


# ---------------------------------------------------------------- Excel
def parse_xlsx(path: Path, display: str) -> dict:
    try:
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - any unreadable workbook gets the same message
        raise CellebriteReportError(f"{display} could not be opened as an Excel report ({exc.__class__.__name__}).") from None
    result = new_result("Cellebrite Excel report", display)
    cellebrite = False
    try:
        for sheet in book.worksheets:
            title = (sheet.title or "").strip()
            rows = sheet.iter_rows(values_only=True)
            header, header_at, data = None, 0, 0
            tag_cols: list[int] = []
            tags: dict[str, int] = {}
            for index, row in enumerate(rows):
                cells = ["" if value is None else str(value).strip() for value in row]
                joined = " ".join(cells)
                if _looks_cellebrite(joined):
                    cellebrite = True
                    result["version"] = result["version"] or _version(joined)
                if header is None:
                    if sum(1 for cell in cells if cell) >= 2 and index < 12:
                        header, header_at = cells, index
                        tag_cols = [i for i, cell in enumerate(cells) if cell.lower() in TAG_NAMES]
                    continue
                if any(cells):
                    data += 1
                    for col in tag_cols:
                        for tag in _split_tags(cells[col] if col < len(cells) else ""):
                            tags[tag] = tags.get(tag, 0) + 1
            if title.lower() in SKIP_SHEETS or header is None:
                continue
            name = {"Calls": "Call Log", "Call History": "Call Log"}.get(title, title)
            result["counts"][name] = result["counts"].get(name, 0) + data
            if tags:
                result["tags"][name] = tags
    finally:
        book.close()
    if not cellebrite and not any(name in KNOWN_NAMES for name in result["counts"]):
        raise CellebriteReportError(f"{display} does not look like a Cellebrite Excel report (no artifact sheets such as Chats or Call Log).")
    return finish(result)


# ---------------------------------------------------------------- entry points
def _sniff(path: Path) -> str:
    with open(path, "rb") as handle:
        head = handle.read(4096)
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as archive:
                names = [n.lower() for n in archive.namelist()[:2000]]
        except zipfile.BadZipFile:
            return "unknown"
        if any(n.endswith("xl/workbook.xml") for n in names):
            return "xlsx"
        if any(Path(n).name == "report.xml" for n in names):
            return "ufdr"
        return "zip"
    if head.startswith(b"%PDF"):
        return "pdf"
    lowered = head.lower()
    if b"<html" in lowered or b"<!doctype html" in lowered:
        return "html"
    if lowered.lstrip().startswith(b"<?xml") or lowered.lstrip().startswith(b"<"):
        return "xml"
    if b"[" in head and b"=" in head:
        return "ufd"
    return "unknown"


def _is_account_package(path: Path, root: Path) -> bool:
    """The Account Package is not the portable case; skip it and its help PDF."""
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        parts = path.parts
    if any(part.lower() == ACCOUNT_PACKAGE_DIR for part in parts):
        return True
    return "account package" in path.name.lower()


def _is_report_xml(path: Path) -> bool:
    name = path.name.lower()
    return name == "report.xml" or name.endswith("_report.xml") or name.endswith(" report.xml")


def _best_in_folder(folder: Path) -> Path:
    found: list[Path] = []
    for index, item in enumerate(folder.rglob("*")):
        if index > MAX_FOLDER_FILES * 10:
            break
        if not item.is_file() or item.suffix.lower() not in (".ufdr", ".xml", ".xlsx", ".html", ".htm", ".pdf"):
            continue
        if _is_account_package(item, folder):
            continue
        if item.suffix.lower() == ".xml" and not _is_report_xml(item):
            continue
        found.append(item)
        if len(found) >= MAX_FOLDER_FILES:
            break
    rank = {".ufdr": 0, ".xml": 1, ".xlsx": 2, ".html": 3, ".htm": 3, ".pdf": 4}
    if not found:
        raise CellebriteReportError(
            f"No Cellebrite report was found in {folder.name} (looked for a .ufdr, report.xml, *_Report.xml, .xlsx, .html or .pdf)."
        )

    def sort_key(path: Path):
        name = path.name.lower()
        preferred = name in ("report.html", "index.html", "report.pdf", "report.xml") or name.endswith("_report.xml")
        return (rank[path.suffix.lower()], 0 if preferred else 1, len(path.parts), name)

    found.sort(key=sort_key)
    return found[0]


def parse_cellebrite_report(raw_path: str, display: str | None = None) -> dict:
    """Read a Cellebrite report file or folder. display is the name shown to the examiner (a dropped file's own name)."""
    path = Path(str(raw_path or "").strip().strip('"')).expanduser()
    if not str(raw_path or "").strip() or not path.exists():
        raise CellebriteReportError("Choose the Cellebrite report (.ufdr, report.xml, Excel, HTML or PDF) or the portable case folder.")
    if path.is_dir():
        inner = _best_in_folder(path)
        result = parse_cellebrite_report(str(inner))
        result["path"] = str(inner)
        result["folder"] = str(path)
        return result
    shown = display or str(path)
    kind = _sniff(path)
    if kind == "ufdr":
        return parse_ufdr(path, shown)
    if kind == "xlsx":
        return parse_xlsx(path, shown)
    if kind == "pdf":
        return parse_pdf(path, shown)
    if kind == "html":
        return parse_html(path, shown)
    if kind == "xml":
        with open(path, "rb") as stream:
            head = stream.read(4096).decode("utf-8", "replace")
        if path.suffix.lower() == ".ufdx" or re.search(r"<\s*(?:\w+:)?(?:ufdx|caseIndex|extractions?)\b", head, re.I) and "pa.cellebrite.com/report" not in head:
            raise CellebriteReportError(f"{Path(shown).name} is a Cellebrite case index (.ufdx), which only points to the extractions. "
                                        "Read the report made from them: the .ufdr, report.xml, Excel, HTML or PDF report.")
        with open(path, "rb") as stream:
            return parse_report_xml(stream, shown)
    if kind == "ufd":
        from acquisition_import import decode_text, parse_ufd
        info = parse_ufd(decode_text(path.read_bytes()))
        if not info.get("device") and not info.get("extraction_type"):
            raise CellebriteReportError(f"{Path(shown).name} is not a Cellebrite report.")
        result = new_result("Cellebrite UFD", shown)
        result["device"] = info.get("device") or {}
        result["extraction_version"] = info.get("software_version") or ""
        result["warnings"].append("A .ufd describes an extraction, not a processed report: it has no artifacts. Read it with Add "
                                  "extraction > Import, and read the Physical Analyzer report here.")
        return finish(result)
    if kind == "zip":
        raise CellebriteReportError(f"{Path(shown).name} is a zip without a report.xml, so it is not a UFDR. Unzip it and choose the folder, or choose the report itself.")
    raise CellebriteReportError(f"{Path(shown).name} is not a Cellebrite report this version can read. Choose a .ufdr, report.xml, "
                                "an Excel (.xlsx), HTML or PDF report from Physical Analyzer / Reader, or the portable case folder.")


# ---------------------------------------------------------------- report writing
def write_cellebrite_artifacts(doc, selected, counts=None, tags=None) -> None:
    """The CELLEBRITE DIGITAL REPORT artifact list, in the AXIOM list's form (numbered heading per type, Arial 11):
    the type, a description, then each tag with its item count and the (DEVICE ARTIFACTS) placeholder; a type
    without tags gets its count and the placeholder."""
    from magnet_artifacts import _artifact_paragraph, _blank_line
    counts, tags = counts or {}, tags or {}
    for name in selected:
        _artifact_paragraph(doc, name.upper(), bold=True, heading=True)
        _blank_line(doc)
        _artifact_paragraph(doc, describe(name))
        _blank_line(doc)
        found = tags.get(name) or {}
        if found:
            for tag, n in found.items():
                _artifact_paragraph(doc, f"Tag: {tag}", underline=True)
                _blank_line(doc)
                _artifact_paragraph(doc, f"This tag contains {n} {'artifact' if int(n) == 1 else 'artifacts'}.")
                _blank_line(doc)
                _artifact_paragraph(doc, "(DEVICE ARTIFACTS)")
                _blank_line(doc)
                _blank_line(doc)
        else:
            if counts.get(name) is not None:
                n = int(counts[name])
                _artifact_paragraph(doc, f"The Cellebrite report lists {n} {'item' if n == 1 else 'items'} of this type.")
                _blank_line(doc)
            _artifact_paragraph(doc, "(DEVICE ARTIFACTS)")
            _blank_line(doc)
            _blank_line(doc)
