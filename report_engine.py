"""Official DFR Word reports for DFR Manager.

Bundled templates stay in Templates/. Working copies live in the DFR Templates
folder beside the program. Paragraph overrides live in data/paragraphs.json.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from copy import deepcopy
from datetime import datetime
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.shared import Pt
from lxml import etree

from paragraphs_defaults import DEFAULT_PARAGRAPHS, LEGACY_FACTORY_OPENINGS, without_warrant_authorization
from magnet_artifacts import apply_artifact_list_numbering, write_artifact_paragraphs
from cellebrite_report import write_cellebrite_artifacts  # NEW-76
from report_photos import apply_photos, template_photo_slots
from paragraphs_manager import (
    PARAGRAPH_META,
    REPORT_TYPES,
    fill_paragraph,
    paragraph_label,
    paragraph_tokens,
    paragraph_when,
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
BLOCK_TAGS = {"py_text", "py_notes", "py_acquire"}
OFFICIAL = {
    "mobile_full": "DFR Mobile.docx",
    "mobile_portable": "DFR Mobile.docx",
    "pc_full": "DFR Computer.docx",
    "pc_portable": "DFR Storage.docx",
    "warrant": "DFR SW Return.docx",
}
FLOW_LABELS = dict(REPORT_TYPES)
# NEW-36: SHA-256 of official templates shipped by earlier versions. A working copy that still matches one of these was
# never edited, so it is replaced by the current official template; an edited copy is left alone (and the report warns).
# Untouched copies of these earlier official templates are replaced on start: the 1.0.0 set and (NEW-37) the NEW-36 set
# shipped with 1.0.1 (same tags, 1.4 MB badge). 1.0.2 ships the user's smaller-graphics versions (about 130 KB each).
# NEW-44 (1.0.5): Mobile, Computer and Storage gain a DEVICE PHOTOS section on page 3 (four untagged picture content
# controls, filled by hand in Word; same tags otherwise), so untouched 1.0.2-1.0.4 copies of those three are replaced too.
# NEW-58 (1.0.11): the user's templates tag those four picture controls PY_PHOTO1..4 (the Write Report 'Device photos'
# step fills them), so untouched 1.0.5-1.0.10 copies of the three are replaced as well; edited copies are kept.
# NEW-81 (1.0.15): the user's 26 Oct 2026 versions of all four (same tags; Mobile moves CELL CARRIER below the SIM /
# memory card rows; smaller spacer rows), so untouched copies of the 1.0.11-1.0.14 set (SW Return: 1.0.2-1.0.14) are
# replaced on start; edited copies are kept (Settings > Templates > Update official templates keeps them as '(previous ...)').
PREVIOUS_OFFICIAL = {
    "dfr mobile.docx": {"d6d4e32ef927c74e5b998d6f073be3ce07f0be2d8e180ba7fb3e4d05e6554196", "d3e7db11306cc8e64e409831ae1f0a7f7b2fcc41ac22a1e242a69524125a6504",
                        "47423cf79b0a2a35826dfb4dd37104b23f122e667def13a81da207c883f66520",   # NEW-44: + the NEW-37 copy shipped in 1.0.2-1.0.4
                        "1a1a74298e29de4576709f970db1f9135bec78a64d64a2ee7ce224dfc8710b59",   # NEW-58: + the NEW-44 copy shipped in 1.0.5-1.0.10
                        "1ea75223e1a74eba23e30063047af68591fda4bde4ddfbcb356bd9de5aef696f"},  # NEW-81: + the NEW-58 copy shipped in 1.0.11-1.0.14
    "dfr computer.docx": {"3cab8130f1a01c6363406024a291f497e9ced5109df4e5e0e8ec81dac9e0199a", "9c4a636c04407ff63697b50291b2993f122cb1b613fe5900921ef8953818cbae",
                          "e403744ee1f106699d95bfdde19dcb7fae4535fa0d7ece2a04fead3453465f58",
                          "50f5a33c1b088b24e4ed8124a5f800df45e402187b579888c4723bc209d2c947",
                          "0c862f5183565ae7c5dd658bf3f080a6f51165349a1734692349ac08956322f3"},
    "dfr storage.docx": {"e27f1688f3522053c1321d9ad2ac632e41ef5b9aadde0c3786cc78e2f1e125a3", "3a794e36857598274051024f71103d044b000282875f9082c5d0f25afc878d24",
                         "7ffdf4ed7bfda70e438a76c1e009d7eb8c5dce0c86753263ca15ed082886bca5",
                         "ba5cbc3b871e69fd056cfba996af0c1ba740e4a9a627afd6846853f8c5d80ae1",
                         "933fbc8430af64660625585d5ff9144a270ae55eabf642c4df1e88eed8965285"},
    "dfr sw return.docx": {"8aec77658421d7f4b22cd0d0fecd672894cb00716812815e25596cd36549b98e", "441112528b6dcc3d3d2b2259a9913e2337d64f5cae8c5494dc3c6d5c66cbdebb",
                           "cfba26a89dac7d0a3fdbc5c00fe36b93ec102d311b7a80bda495b32c52bb9a0c"},   # NEW-81: the copy shipped in 1.0.2-1.0.14
}
# NEW-36: tags the current official templates use that older copies lack (used to spot an outdated working copy).
# NEW-58: + the PY_PHOTO1..4 photo boxes (an edited older copy has no Device photos step until it is updated).
NEW36_TAGS = {
    "dfr mobile.docx": {"PY_INTAKEDATE", "PY_CELLEBRITEPA", "PY_CONDGOOD", "PY_SIMYES", "PY_MEMCARDYES", "PY_PHOTO1", "PY_PHOTO2", "PY_PHOTO3", "PY_PHOTO4"},
    "dfr computer.docx": {"PY_INTAKEDATE", "PY_TYPELAPTOP", "PY_CVIPYES", "PY_PHOTO1", "PY_PHOTO2", "PY_PHOTO3", "PY_PHOTO4"},
    "dfr storage.docx": {"PY_INTAKEDATE", "PY_TYPELOOSEHD", "PY_CVIPYES", "PY_PHOTO1", "PY_PHOTO2", "PY_PHOTO3", "PY_PHOTO4"},
    "dfr sw return.docx": {"PY_GRIFFEYEVER"},
}
# NEW-36: device condition (Mobile) -> template checkbox
CONDITIONS = {"Good": "PY_CONDGOOD", "Scratched / Cracked": "PY_CONDSCRATCH", "Severely Cracked": "PY_CONDCRACKED", "Not Working": "PY_CONDNOTWORK"}
STORAGE_TYPES = {"loose hard drive": "PY_TYPELOOSEHD", "external hard drive": "PY_TYPEEXTERNALHD", "usb flash drive": "PY_TYPEFLASHDRIVE",
                 "memory card": "PY_TYPEMEMORYCARD"}
# Names used in report prose. The short keys stay internal.
DISPLAY_NAMES = {
    "cellebrite": "Cellebrite",
    "graykey": "GrayKey",
    "ftk": "FTK Imager",
    "xways": "X-Ways",
    "dc": "Cellebrite Digital Collector",
    "axiom": "Axiom",
    "griffeye": "Griffeye",
    "examine": "Examine",
    "tx1": "Tableau TX1",
}
LAST_WARNINGS: list[str] = []


def report_warnings() -> list[str]:
    return list(LAST_WARNINGS)


def display_name(key: str) -> str:
    return DISPLAY_NAMES.get(key, key)


def join_names(names: list[str]) -> str:
    names = [name for name in names if name]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundle_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def bundled_dir() -> Path:
    return bundle_root() / "Templates"


def paragraphs_path() -> Path:
    path = app_root() / "data" / "paragraphs.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def load_overrides() -> dict:
    path = paragraphs_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_overrides(data: dict) -> None:
    paragraphs_path().write_text(json.dumps(data, indent=2), encoding="utf-8")


_OFFENSE_RE = re.compile(r"\{[^{}]*\}|\bOffenses?\b")


def lower_offense(text: str) -> str:
    """NEW-141 (1.0.32): the word 'offense' in report paragraph prose is lower case ('...the offense under
    investigation'). 'Offense' stays only as the first word of a sentence or line. {Tokens} (and so the case's own
    crime / 'Offense City' values) and ALL-CAPS headings are never touched. Applied each time paragraphs are read, so
    wording saved by the user in Settings > Report wording is corrected without rewriting the saved file."""
    text = text or ""

    def fix(match):
        word = match.group(0)
        if word.startswith("{"):
            return word
        before = text[:match.start()]
        if not before.strip() or re.search(r"(?:[.!?:][\"')\]]*[ \t]+|\n[ \t]*)$", before):
            return word  # first word of a sentence or line
        return word.lower()
    return _OFFENSE_RE.sub(fix, text)


def _norm_paragraph(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def tidy_filled_paragraph(text: str) -> str:
    """Never leave blank leftover spaces or a space before a period."""
    text = re.sub(r"[ \t]{2,}", " ", text or "")
    text = re.sub(r" +([.,;:])", r"\1", text)
    return text


def apply_intake_owner_fallbacks(text: str, data: dict) -> str:
    """NEW-136: drop the Intake date / releasing officer / owner clauses when those values are blank.

    With no Intake record: 'On {DFR_Intake_Date} ' and ' by {Intake_ReleaseOfficer}' go, leaving
    'I was provided this particular device, an Apple iPhone 13.'
    With no owner: ', which I was advised this device belongs to {Device_Owner},' goes, leaving
    'This particular device will be referred to as the source device throughout the remainder of this report.'
    """
    text = text or ""
    data = data or {}
    if not str(data.get("DFR_Intake_Date") or "").strip():
        text = re.sub(r"On \{DFR_Intake_Date\} ", "", text)
    if not str(data.get("Intake_ReleaseOfficer") or "").strip():
        text = re.sub(r",? by \{Intake_ReleaseOfficer\}", "", text)
    if not str(data.get("Device_Owner") or "").strip():
        text = re.sub(r", which I was advised this device belongs to \{Device_Owner\},", "", text)
    return text


def migrate_saved_openings() -> None:
    """NEW-136 / NEW-137: if paragraphs.json still holds the previous factory opening, drop that
    override so the new default is used. A customized Case Agent opening still loses only the
    'authorized by a search warrant' sentence. The file is rewritten only when something changes."""
    path = paragraphs_path()
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict):
        return
    changed = False
    for kind, bucket in list(data.items()):
        if not isinstance(bucket, dict):
            continue
        factory = DEFAULT_PARAGRAPHS.get(kind) or {}
        for key, text in list(bucket.items()):
            if not isinstance(text, str):
                continue
            if (kind, key) in LEGACY_FACTORY_OPENINGS and _norm_paragraph(text) == _norm_paragraph(LEGACY_FACTORY_OPENINGS[(kind, key)]):
                bucket.pop(key)
                changed = True
                continue
            # NEW-137 only: drop the authorization sentence. Do not apply lower_offense here —
            # NEW-141 leaves 'Offense' in the saved file and corrects it when the wording is read.
            cleaned = without_warrant_authorization(text)
            if key in factory and _norm_paragraph(cleaned) == _norm_paragraph(factory[key]):
                bucket.pop(key)
                changed = True
                continue
            if cleaned != text:
                bucket[key] = cleaned
                changed = True
        if not bucket:
            data.pop(kind, None)
            changed = True
    if changed:
        try:
            save_overrides(data)
        except OSError:
            pass


def paragraphs_for(kind: str) -> dict:
    migrate_saved_openings()
    base = dict(DEFAULT_PARAGRAPHS.get(kind, {}))
    overrides = load_overrides().get(kind) or {}
    if isinstance(overrides, dict):
        # Saved edits to paragraphs that no longer exist (e.g. the removed transfer
        # openings) are ignored rather than shown or used.
        base.update({k: v for k, v in overrides.items() if k in base and isinstance(v, str)})
    return {key: lower_offense(without_warrant_authorization(text)) for key, text in base.items()}  # NEW-141, NEW-137


def paragraph_catalog(kind: str) -> list[dict]:
    current = paragraphs_for(kind)
    factory = {key: lower_offense(without_warrant_authorization(text)) for key, text in DEFAULT_PARAGRAPHS.get(kind, {}).items()}  # NEW-141, NEW-137
    rows = []
    for key, text in current.items():
        rows.append({
            "key": key,
            "label": paragraph_label(kind, key),
            "when": paragraph_when(kind, key),
            "text": text,
            "tokens": paragraph_tokens(text),
            "modified": text != factory.get(key, text),
        })
    return rows


def save_paragraph(kind: str, key: str, text: str) -> None:
    if kind not in DEFAULT_PARAGRAPHS or key not in DEFAULT_PARAGRAPHS[kind]:
        raise ValueError("Unknown paragraph")
    text = lower_offense(without_warrant_authorization(text))  # NEW-141, NEW-137
    data = load_overrides()
    # Drop saved edits for paragraphs that no longer exist while we are rewriting the file.
    bucket = {k: v for k, v in (data.get(kind) or {}).items() if k in DEFAULT_PARAGRAPHS[kind]}
    if text == DEFAULT_PARAGRAPHS[kind][key]:
        bucket.pop(key, None)
    else:
        bucket[key] = text
    if bucket:
        data[kind] = bucket
    else:
        data.pop(kind, None)
    save_overrides(data)


def revert_paragraphs(kind: str = "", key: str = "") -> None:
    data = load_overrides()
    if not kind:
        save_overrides({})
        return
    if kind not in data:
        return
    if key:
        data[kind].pop(key, None)
        if not data[kind]:
            data.pop(kind, None)
    else:
        data.pop(kind, None)
    save_overrides(data)


def _sha256(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_templates(folder: Path, skip: set[str] | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    source = bundled_dir()
    skipped = {name.casefold() for name in (skip or set())}
    if source.is_dir():
        for path in source.glob("*.docx"):
            if path.name.casefold() in skipped:
                continue
            dest = folder / path.name
            if not dest.exists():
                shutil.copy2(path, dest)
            elif dest.resolve() != path.resolve() and _sha256(dest) in PREVIOUS_OFFICIAL.get(path.name.casefold(), ()):
                # NEW-36: an untouched copy of an older official template is brought up to date.
                shutil.copy2(path, dest)
    return folder


def template_tags(path: Path) -> set[str]:
    """Every content-control tag in a .docx (document, headers, footers), upper case, spaces trimmed."""
    import zipfile
    found = set()
    try:
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                if re.match(r"word/(document|header\d*|footer\d*)\.xml$", name):
                    found.update(tag.strip().upper() for tag in re.findall(r'<w:tag w:val="([^"]*)"', archive.read(name).decode("utf-8", "ignore")))
    except (OSError, zipfile.BadZipFile):
        return set()
    return found


def outdated_template(path: Path) -> bool:
    """NEW-36: a working copy of an official template that lacks the tags the current version uses."""
    wanted = NEW36_TAGS.get(path.name.casefold())
    return bool(wanted) and path.is_file() and not wanted <= template_tags(path)


def update_official_templates(folder: Path) -> list[str]:
    """NEW-36 (Settings > Templates): put the current official templates in the working folder. An existing copy that
    differs is kept beside it as '<name> (previous <date>).docx'. Returns the names replaced."""
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H%M")
    done = []
    for path in sorted(bundled_dir().glob("*.docx")):
        dest = folder / path.name
        if dest.exists():
            if dest.resolve() == path.resolve() or _sha256(dest) == _sha256(path):
                continue
            shutil.copy2(dest, folder / f"{dest.stem} (previous {stamp}).docx")
        shutil.copy2(path, dest)
        done.append(path.name)
    return done


FLOW_ORDER = ["mobile_full", "mobile_portable", "pc_full", "pc_portable", "warrant"]  # NEW-140 (1.0.32): the order flows are listed in


def template_flow_rank(name: str) -> int:
    """NEW-140: where a template sits in the flow order (Mobile, Computer, Storage, SW Return) by the type word in its
    file name; templates with no type word (and blank FPR forms) come after, by name."""
    for rank, kind in enumerate(FLOW_ORDER):
        if template_matches(name, kind):
            return rank
    return len(FLOW_ORDER)


def list_templates(folder: Path) -> list[dict]:
    folder.mkdir(parents=True, exist_ok=True)
    official = {name.casefold() for name in OFFICIAL.values()}
    rows = []
    for path in sorted(folder.glob("*.docx"), key=lambda p: (template_flow_rank(p.name), p.name.casefold(), p.name)):
        rows.append({
            "name": path.name,
            "official": path.name.casefold() in official,
            "outdated": outdated_template(path),
            "size": path.stat().st_size,
            "photo_slots": template_photo_slots(path),  # NEW-58: PY_PHOTO1..4 boxes -> the Write Report 'Device photos' step
        })
    return rows


def default_flow(evidence_type: str) -> str:
    kind = (evidence_type or "").casefold()
    if kind == "sw data":
        return "warrant"
    if kind in {"cpu", "storage device", "loose drive"}:
        return "pc_full" if kind == "cpu" else "pc_portable"
    return "mobile_full"


# NEW-42: users rename templates but keep the type word in the file name ('DCI DFR Mobile (10.26).docx'). The default
# template for a flow is the one whose name has that flow's type word (case-insensitive; '_', '-', '.' count as spaces).
TEMPLATE_TYPES = {"mobile_full": "mobile", "mobile_portable": "mobile", "pc_full": "computer", "pc_portable": "storage", "warrant": "sw"}
TEMPLATE_WORDS = {
    "mobile": ("mobile",),
    "computer": ("computer",),
    "storage": ("storage",),
    "sw": ("sw data", "swdata", "sw return", "swreturn", "sw returns", "search warrant"),  # the shipped one is 'DFR SW Return.docx'
}


def _template_words(name: str) -> str:
    stem = Path(name or "").stem.casefold()
    return " " + re.sub(r"[\s_\-.]+", " ", stem).strip() + " "


def is_fpr_template(name: str) -> bool:
    """A blank FPR form saved among the report templates is never offered as a report default."""
    return " fpr " in _template_words(name)


def template_matches(name: str, kind: str) -> bool:
    """True when the file name has the type word of the flow 'kind' ('Mobile' anywhere for the Mobile flows; the SW
    variants as whole words, so 'DFR SW Return', 'SW_Data', 'swdata' match but 'Swatch' does not)."""
    want = TEMPLATE_TYPES.get(kind, "")
    if not want or is_fpr_template(name):
        return False
    words = _template_words(name)
    if want == "sw":
        return any(" " + key + " " in words for key in TEMPLATE_WORDS["sw"])
    return want in words


def suggested_template(kind: str, templates: list[dict], recent: dict | None = None) -> str:
    """NEW-42: the default template for a flow. Templates whose name has the flow's type word win: the one used most
    recently for that type if it is still there, else the first alphabetically. With no such name, the old choice: the
    official name if present, else the first template that is not a blank FPR form, else the first one."""
    names = [row["name"] for row in templates]
    matches = sorted((name for name in names if template_matches(name, kind)), key=str.casefold)
    if matches:
        last = (recent or {}).get(TEMPLATE_TYPES.get(kind, ""), "")
        same = [name for name in matches if name.casefold() == str(last or "").casefold()]
        return same[0] if same else matches[0]
    preferred = OFFICIAL.get(kind, "")
    if preferred in names:
        return preferred
    usable = [name for name in names if not is_fpr_template(name)]
    return usable[0] if usable else names[0] if names else preferred


def _mdy(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = None
    for pattern in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y"):
        try:
            parsed = datetime.strptime(text[:10], pattern)
            break
        except ValueError:
            continue
    if not parsed:
        return text
    written = parsed.strftime("%A, %B %d, %Y")
    return written.replace(" 0", " ")


def _abbr(name: str) -> str:
    words = [w for w in re.split(r"\s+", (name or "").strip()) if w and w.lower() not in {"of", "the", "and", "a", "an"}]
    if not words:
        return ""
    if len(name.strip()) <= 4:
        return name.strip().upper()
    return "".join(word[0].upper() for word in words)


def _article(word: str) -> str:
    """'a' or 'an' by how the next word sounds: an Arson, an HP, an 8 GB, a USB, a Unified."""
    text = (word or "").strip()
    if not text:
        return "a"
    first = re.split(r"[\s\-/]", text)[0]
    digits = re.match(r"\d+", first)
    if digits:
        number = digits.group(0)
        return "an" if number.startswith("8") or number in {"11", "18"} or (len(number) in (5, 6) and number[:2] in {"11", "18"}) else "a"
    letters = re.sub(r"[^A-Za-z]", "", first)
    if not letters:
        return "a"
    if letters.isupper() and 1 < len(letters) <= 5:
        return "an" if letters[0] in "AEFHILMNORSX" else "a"
    lower = letters.lower()
    if lower.startswith(("uni", "use", "usu", "uti", "eu", "one", "once")):
        return "a"
    if lower.startswith(("hour", "honest", "honor", "heir")):
        return "an"
    return "an" if lower[0] in "aeiou" else "a"


_ARTICLE_RE = re.compile(r"\b([Aa])n? (\{([A-Za-z_][A-Za-z0-9_]*)\})")


def fix_articles(text: str, data: dict) -> str:
    """Make 'a {Token}' read 'an' when the filled value starts with a vowel sound."""
    def swap(match):
        value = str(data.get(match.group(3)) or "")
        article = _article(value) if value else "a"
        if match.group(1) == "A":
            article = article.capitalize()
        return f"{article} {match.group(2)}"
    return _ARTICLE_RE.sub(swap, text or "")


def _title_case(value: str) -> str:
    """Capitalize names typed all lower or all upper case; keep mixed case as typed (McDonald, D'Angelo)."""
    text = (value or "").strip()
    if len(text) <= 2:
        return text.upper()
    if text != text.lower() and text != text.upper():
        return text
    return " ".join(part.capitalize() for part in text.split())


def _capacity(evidence: dict) -> str:
    amount = str(evidence.get("size_text") or "").strip()
    scale = str(evidence.get("size_scale") or "").strip()
    if not amount:
        return ""
    return f"{amount} {scale}".strip()


def _software_name(value: str) -> str:
    text = (value or "").casefold()
    if "graykey" in text or "gray key" in text:
        return "graykey"
    if "cellebrite" in text or "ufed" in text:
        return "cellebrite"
    if "tx1" in text or "tableau" in text:
        return "tx1"
    if "ftk" in text:
        return "ftk"
    if "x-ways" in text or "xways" in text:
        return "xways"
    if "collector" in text:
        return "dc"
    if "axiom" in text:
        return "axiom"
    if "griffeye" in text:
        return "griffeye"
    if "examine" in text:
        return "examine"
    return text


def token_data(case: dict, evidence: dict, acquisition: dict, options: dict, settings: dict) -> dict:
    role = "Case Agent" if (case.get("examiner_role") or "").casefold() in {"investigator", "case agent"} else "Agency Assist"
    examiner_title = settings.get("examiner_title") or ""
    examiner_name = _person_name(case.get("examiner") or settings.get("examiner") or "", examiner_title)
    examiner_agency = settings.get("agency") or ""
    request_agency = examiner_agency if role == "Case Agent" and not case.get("agency") else (case.get("agency") or "")
    request_title = examiner_title if role == "Case Agent" and not case.get("badge") else (case.get("badge") or "")
    request_officer = examiner_name if role == "Case Agent" and not case.get("requester") else (case.get("requester") or "")
    last_name = request_officer.strip().split()[-1] if request_officer.strip() else ""
    model = evidence.get("model") or ""
    make = evidence.get("brand") or ""
    kind = (evidence.get("evidence_type") or "").casefold()
    if kind in {"storage device", "loose drive"}:
        source = "source drive"
    elif kind == "cpu":
        source = "source computer"
    else:
        source = "source device"
    capacity = _capacity(evidence)
    tool = _software_name(options.get("acquisition_tool") or (acquisition or {}).get("software") or "")
    version = options.get("acquisition_version") or (acquisition or {}).get("software_version") or ""
    processing = [name for name in ("axiom", "cellebrite", "griffeye", "examine", "xways") if options.get(f"proc_{name}")]
    # Axiom and Examine are one checkbox in the exam form; name the product once.
    shown = [name for name in processing if not (name == "examine" and "axiom" in processing)]
    report_software = join_names([display_name(name) for name in shown])
    tool_name = display_name(tool) if tool else ""
    return {
        "DFR_Num": evidence.get("evidence_number") or "",
        "Case_Number": case.get("case_number") or "",
        # NEW-36: the Evidence number is the agency's package number (optional); the DFR number is the examiner's item id.
        "evidence_ID": evidence.get("agency_number") or "",
        "Intake_Date": evidence.get("intake_date") or "",
        # NEW-136: the Intake custody record for this item's DFR number (date and the From / releasing person).
        "DFR_Intake_Date": _mdy(evidence.get("intake_date") or options.get("dfr_intake_date") or ""),
        "Intake_ReleaseOfficer": (evidence.get("intake_from_person") or options.get("intake_release_officer") or "").strip(),
        "Request_Date": _mdy(case.get("opened_on")),
        "Device_Owner": evidence.get("owner") or case.get("owner") or "",
        "Request_Agency": request_agency,
        "Request_Agency_Abbr": _abbr(request_agency),
        "Request_Title": _title_case(request_title),
        "Request_Title_Abbr": request_title,
        "Request_Officer": _title_case(request_officer),
        "Request_Officer_LastName": last_name,
        "Request_Case": case.get("crime") or case.get("offense") or "",
        "Examiner_Title": _title_case(examiner_title),
        "Examiner_Name": examiner_name,
        "Examiner_Agency": examiner_agency,
        "Examiner_Agency_Abbr": _abbr(examiner_agency),
        "Role_Type": role,
        "device_manufacturer": make,
        "device_model": model,
        "device_PCMan": make,
        "device_PCMod": model,
        "device_PCSerial": evidence.get("unique_id") or "",
        "device_capacity": capacity,
        "device_type": evidence.get("device_type") or evidence.get("evidence_type") or "",
        "source_device": source,
        "hd_make": evidence.get("hd_make") or make,
        "hd_model": evidence.get("hd_model") or model,
        "article": _article(make or model),
        "Report_Article": _article(report_software or tool_name),
        "SW_Date": _mdy(options.get("sw_date")),
        "Time_Frame_Start": _mdy(evidence.get("tf_start") or options.get("tf_start")),
        "Time_Frame_End": _mdy(evidence.get("tf_end") or options.get("tf_end")),
        "Warrant_Service_Date": _mdy(evidence.get("warrant_served") or options.get("sw_date")),
        "Data_Return_Date": _mdy(evidence.get("data_returned") or options.get("return_date")),
        "Service_Provider": evidence.get("provider") or options.get("provider") or "",
        "Account_Owner": evidence.get("owner") or "",  # NEW-37: {Account_Owner} = the item's Owner (saved paragraphs keep working)
        "Account_Identifier": evidence.get("account_id") or "",
        "Data_Size": capacity or options.get("data_size") or "",
        "Forensic_Software": report_software,
        "Report_Software": report_software,
        "formatted_date": _mdy((acquisition or {}).get("acquire_date") or options.get("image_date")),
        "tool": tool,
        "tool_version": version,
        "extraction_tool": tool_name,
        "extraction_type": (acquisition or {}).get("extraction_type") or options.get("extraction_type") or "",
        "extraction_serial": (acquisition or {}).get("extraction_serial") or "",
        "FTK_OS": version if tool == "ftk" else "",
        "TX1_OS": version if tool == "tx1" else "",
        "DC_OS": version if tool == "dc" else "",
        "xways_OS": version if tool == "xways" else "",
        "processing": processing,
        # NEW-68: every extraction of the item (date order) and the latest version recorded per extraction tool.
        "extractions": extraction_runs(options),
        "tool_versions": _tool_versions(options),
    }


def extraction_runs(options: dict) -> list:
    """NEW-68: the item's extractions, in date order, as paragraph values ({formatted_date}, {extraction_tool},
    {extraction_type}, ...). Empty when the item has one extraction or none: the report then works as before."""
    rows = options.get("extractions") or []
    if len(rows) < 2:
        return []
    runs = []
    for row in rows:
        tool = _software_name(row.get("software") or "")
        runs.append({
            "tool": tool,
            "tool_version": row.get("software_version") or "",
            "extraction_tool": DISPLAY_NAMES.get(tool) or (row.get("software") or "").strip(),
            "formatted_date": _mdy(row.get("acquire_date")),
            "extraction_type": row.get("extraction_type") or "",
        })
    return runs


def _tool_versions(options: dict) -> dict:
    versions = {}
    for row in options.get("extractions") or []:
        tool = _software_name(row.get("software") or "")
        if tool and row.get("software_version"):
            versions[tool] = row["software_version"]   # date order: the latest extraction with that tool wins
    return versions


def _person_name(value: str, title: str = "") -> str:
    text = (value or "").strip()
    prefix = (title or "").strip()
    if prefix and text.casefold().startswith(prefix.casefold() + " "):
        text = text[len(prefix):].strip()
    return text


def _single_space(paragraph) -> None:
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(0)
    fmt.space_after = Pt(0)
    fmt.line_spacing = 1.0
    element = paragraph._element
    ppr = element.find(f"{{{W_NS}}}pPr")
    if ppr is None:
        ppr = OxmlElement("w:pPr")
        element.insert(0, ppr)
    spacing = ppr.find(f"{{{W_NS}}}spacing")
    if spacing is None:
        spacing = OxmlElement("w:spacing")
        ppr.append(spacing)
    spacing.set(f"{{{W_NS}}}before", "0")
    spacing.set(f"{{{W_NS}}}after", "0")
    spacing.set(f"{{{W_NS}}}line", "240")
    spacing.set(f"{{{W_NS}}}lineRule", "auto")


ARIAL_SLOTS = ("ascii", "hAnsi", "cs", "eastAsia")
_THEME_SLOTS = ("asciiTheme", "hAnsiTheme", "cstheme", "eastAsiaTheme")
_NOT_TEXT = ("drawing", "pict", "object")


def _arial_rpr(rpr) -> None:
    """NEW-69: explicit Arial for the ascii, hAnsi, cs and eastAsia slots of a run (or paragraph mark) property set.
    Theme attributes (asciiTheme="minorHAnsi" ...) win over plain names on the same element, so they are removed;
    nothing else (size, bold, underline, caps, colour) is touched."""
    fonts = rpr.find(f"{{{W_NS}}}rFonts")
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        style = rpr.find(f"{{{W_NS}}}rStyle")
        if style is not None:
            style.addnext(fonts)
        else:
            rpr.insert(0, fonts)
    for name in _THEME_SLOTS:
        fonts.attrib.pop(f"{{{W_NS}}}{name}", None)
    for name in ARIAL_SLOTS:
        fonts.set(f"{{{W_NS}}}{name}", "Arial")


def _arial_run(run) -> None:
    if any(child.tag.split("}")[-1] in _NOT_TEXT for child in run.iter()):
        return  # pictures (PY_PHOTOn) are not text
    rpr = run.find(f"{{{W_NS}}}rPr")
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        run.insert(0, rpr)
    _arial_rpr(rpr)


def _arial_mark(paragraph) -> None:
    """The paragraph mark: the font of an empty line (the blank lines between narrative paragraphs) and of a list number."""
    ppr = paragraph.find(f"{{{W_NS}}}pPr")
    if ppr is None:
        ppr = OxmlElement("w:pPr")
        paragraph.insert(0, ppr)
    rpr = ppr.find(f"{{{W_NS}}}rPr")
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        later = [child for child in ppr if child.tag.split("}")[-1] in ("sectPr", "pPrChange")]
        if later:
            later[0].addprevious(rpr)
        else:
            ppr.append(rpr)
    _arial_rpr(rpr)


def arial_content(element) -> None:
    """NEW-69: every run (space-only ones included) and paragraph mark the engine wrote into `element` is Arial."""
    if element is None:
        return
    for run in element.iter(f"{{{W_NS}}}r"):
        _arial_run(run)
    for paragraph in element.iter(f"{{{W_NS}}}p"):
        _arial_mark(paragraph)


def _add(doc: Document, text: str, data: dict, heading: bool = False) -> None:
    text = apply_intake_owner_fallbacks(without_warrant_authorization(text or ""), data)
    text = fix_articles(text or "", data)
    blanks_found = getattr(doc, "blank_tokens", None)
    if blanks_found is not None:
        for name in paragraph_tokens(text):
            value = data.get(name)
            if value is None or str(value).strip() == "":
                if name not in blanks_found:
                    blanks_found.append(name)
    filled = tidy_filled_paragraph(fill_paragraph(text or "", data)).strip()
    if not filled:
        return
    # NEW-36: a short line in capitals ("FORENSIC EXTRACTION", "FINDINGS OF FORENSIC EXAMINATION", "FORENSIC PROCESSING:")
    # is a heading: bold and underlined in every report.
    styled = heading or (len(filled) < 60 and filled == filled.upper() and any(ch.isalpha() for ch in filled)
                       and "\n" not in filled and not filled.startswith(("*", "-", "\u2022")) and "<" not in filled)
    if any((item.text or "").strip() for item in doc.paragraphs):
        # NEW-51: as in the old DFR Report Writer, a paragraph's own leading line breaks set the space above it
        # ("\n\nAXIOM DIGITAL REPORT" and the other section headers: two blank lines; body text: one).
        leading = len(text) - len(text.lstrip("\n"))
        blanks = 2 if heading else max(1, min(leading, 2))
        for _ in range(blanks):
            blank = doc.add_paragraph("")
            _single_space(blank)
            _arial_mark(blank._element)  # NEW-69: the blank line between paragraphs is Arial too
    for index, part in enumerate(filled.split("\n")):
        if not part and index == 0:
            continue
        paragraph = doc.add_paragraph("" if not part else part)
        _single_space(paragraph)
        for run in paragraph.runs:
            run.font.name = "Arial"
            run.font.size = Pt(11)
            run.bold = styled
            run.underline = styled
        if styled and not paragraph.runs:
            run = paragraph.add_run(part)
            run.font.name = "Arial"
            run.font.size = Pt(11)
            run.bold = True
            run.underline = True
        arial_content(paragraph._element)  # NEW-69: all four font slots and the paragraph mark


def _add_verbatim(doc: Document, text: str) -> None:
    """NEW-139: text written line for line (an imaging log): Arial 11, single spaced, not bold, blank lines kept as
    empty paragraphs, leading spaces / tabs kept. Nothing is filled in or restyled."""
    body = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not body.strip():
        return
    for line in body.split("\n"):
        paragraph = doc.add_paragraph()
        _single_space(paragraph)
        if line:
            run = paragraph.add_run(line.rstrip())
            run.font.name = "Arial"
            run.font.size = Pt(11)
        arial_content(paragraph._element)  # NEW-69: all four font slots and the paragraph mark


def _authority_key(legal: str) -> str:
    text = (legal or "").casefold()
    if "consent" in text and "implied" not in text:
        return "auth_c"
    if "sw" in text or "warrant" in text:
        return "auth_sw"
    if "implied" in text:
        return "auth_i"
    if "parole" in text:
        return "auth_p"
    return ""


MEDIA_PARENTS = ("Pictures", "Videos")
MEDIA_KINDS = ("Child Pornography", "Child Erotica", "Age Difficult")
NO_ARTIFACTS_NOTE = "(INSERT ARTIFACTS)"


def report_artifacts(options: dict) -> list:
    """NEW-51: the artifact names the report writes, Pictures / Videos sub-tags included.

    Exams saved before 1.0.8 kept the Child Pornography / Child Erotica / Age Difficult sub-tags only in the
    AXIOM tag map (the form dropped the ticks). Unless the exam was saved with the sub-tag ticks
    (media_subtags_saved), a sub-tag the AXIOM report had is written when its Pictures / Videos parent is ticked,
    as the old DFR Report Writer did when it read the report."""
    names = [name for name in (options.get("artifacts") or []) if name]
    if not options.get("media_subtags_saved"):
        tags = options.get("artifact_tags") or {}
        for parent in MEDIA_PARENTS:
            if parent not in names:
                continue
            for kind in MEDIA_KINDS:
                sub = f"{parent} -- {kind}"
                if sub in tags and sub not in names:
                    names.append(sub)
    # A sub-tag without its parent is written under the parent, as the old program's picker required.
    for name in list(names):
        if " -- " in name:
            parent = name.split(" -- ", 1)[0]
            if parent in MEDIA_PARENTS and parent not in names:
                names.append(parent)
    return names


def _artifact_platforms(kind: str, evidence: dict) -> list:
    """NEW-51: the Magnet guide platforms tried first for an artifact the AXIOM report did not place, per flow (old program)."""
    if kind == "warrant":
        return ["Cloud", "Android", "iOS", "Computer", "macOS", "Chromebook", "Refined Results"]
    if kind.startswith("pc"):
        return ["Computer", "macOS", "Chromebook", "Cloud", "Refined Results"]
    hint = " ".join(str(evidence.get(key) or "") for key in ("brand", "model", "os", "device_type")).casefold()
    if any(word in hint for word in ("apple", "iphone", "ipad", "ipod", "ios")):
        return ["iOS", "Android", "Cloud", "Refined Results"]
    return ["Android", "iOS", "Cloud", "Refined Results"]


def build_narrative(kind: str, data: dict, evidence: dict, options: dict) -> Document:
    """The PY_TEXT narrative. NEW-51: paragraphs, conditions and order follow the old DFR Report Writer's
    generate_paragraphs for each flow (mobile_full_exam, mobile_portable_case, pc_full_exam, pc_portable_case,
    sw_data_review), except for the later decisions kept on purpose: no transfer paragraphs (086278f), a blank
    Airplane mode leaves its paragraph out and the processing header / paragraphs follow the processing software
    ticked (913aef6, NEW-43), and the PC Portable Case Agent opening (one_a_*, DFR-005)."""
    paragraphs = paragraphs_for(kind)
    doc = Document()
    role = data.get("Role_Type")
    case_agent = role == "Case Agent"
    no_extract = bool(options.get("no_extraction"))
    no_evidence = bool(options.get("no_evidence"))
    # NEW-54 (1.0.9): the multiple-extraction paragraphs only for a Cellebrite extraction, as the old program asked
    # "Were additional extractions performed?" only after a Cellebrite UFD was loaded.
    multiple = bool(options.get("multiple_extractions")) and data.get("tool") == "cellebrite"
    airplane_text = (evidence.get("airplane") or options.get("airplane") or "").casefold()
    airplane = airplane_text == "yes"
    airplane_known = airplane_text in {"yes", "no"}
    legal = evidence.get("legal") or ""
    tool = data.get("tool")
    processing = set(data.get("processing") or [])
    axiom = "axiom" in processing or "examine" in processing
    device = (evidence.get("evidence_type") or "").casefold()
    # NEW-36: a loose hard drive is a Storage Device with device type "Loose Hard Drive" (the old "Loose Drive" type too).
    loose = "loose" in device or ("storage" in device and "loose" in (evidence.get("device_type") or "").casefold())
    device_key = "loose" if loose else "storage" if "storage" in device else "computer"
    artifacts = report_artifacts(options)

    doc.missing_keys = []
    doc.blank_tokens = []
    doc.skipped = []

    def use(key: str, heading: bool = False) -> None:
        if not key:
            return
        if key not in paragraphs:
            doc.missing_keys.append(key)
            return
        _add(doc, paragraphs.get(key, ""), data, heading)

    def extraction_paragraphs(prefix: str) -> None:
        """The extraction paragraph(s) (five_* Mobile Full, six_* Mobile Portable Case). As in the old DFR Report
        Writer, the paragraph follows the extraction tool: GrayKey -> *_graykey, otherwise *_cellebrite, or
        *_cellebrite_multiple when 'additional extractions' is ticked (NEW-54: Cellebrite only).
        NEW-68: an item with several extractions gets one paragraph per extraction, in date order, each with its own
        date, tool and type. With 'additional extractions' ticked the Cellebrite extractions share one
        *_cellebrite_multiple paragraph (the first one's date) that lists their types.
        NEW-71 (1.0.14): only the first paragraph (earliest date) is the full one; each later one is the brief
        *_also paragraph that builds on it ('On <date>, I also connected ... and, utilizing ..., obtained ...'),
        so 'I began the process ... After taking photographs ...' is not repeated."""
        multiple_key = f"{prefix}_cellebrite_multiple" if f"{prefix}_cellebrite_multiple" in paragraphs else f"{prefix}_cellebrite"
        runs = data.get("extractions") or []
        if not runs:
            if tool == "graykey":
                use(f"{prefix}_graykey")
            else:
                use(multiple_key if multiple else f"{prefix}_cellebrite")
            return
        cellebrite_runs = [run for run in runs if run["tool"] == "cellebrite"]
        grouped = bool(options.get("multiple_extractions")) and bool(cellebrite_runs)
        written_group = False
        written_any = False
        for run in runs:
            if run["tool"] == "graykey":
                key = f"{prefix}_graykey"
            elif run["tool"] == "cellebrite" and grouped:
                if written_group:
                    continue
                written_group = True
                key = multiple_key
            else:
                key = f"{prefix}_cellebrite"
            if key not in paragraphs:
                doc.missing_keys.append(key)
                continue
            text_key = f"{key}_also" if written_any and f"{key}_also" in paragraphs else key  # NEW-71
            written_any = True
            text = paragraphs.get(text_key, "")
            if key == multiple_key and grouped:
                more = [other["extraction_type"] for other in cellebrite_runs[1:] if other["extraction_type"]]
                if more and "<ADD ADDITIONAL EXTRACTION TYPE>" in text:
                    text = text.replace("<ADD ADDITIONAL EXTRACTION TYPE>", " \n* ".join(more))
            _add(doc, text, {**data, **run})

    def authority(skip_sw_for_case_agent: bool) -> None:
        key = _authority_key(legal)
        # Old Mobile / PC Full: a Case Agent's own search warrant is already in the opening paragraph.
        if skip_sw_for_case_agent and case_agent and key == "auth_sw":
            return
        use(key)

    def add_artifacts(placeholder: bool) -> None:
        """The numbered artifact list (numbering is applied in fill_document), one blank line below the header."""
        if artifacts:
            _single_space(doc.add_paragraph(""))
            write_artifact_paragraphs(
                doc,
                artifacts,
                style="mobile",
                preferred_platforms=_artifact_platforms(kind, evidence),
                sources=options.get("artifact_sources") or {},
                report_tags=options.get("artifact_tags") or {},
                tag_counts=options.get("artifact_counts") or {},
            )
        elif placeholder:
            _add(doc, NO_ARTIFACTS_NOTE, data)

    def artifacts_header() -> None:
        use("seventeen", heading=True) if "seventeen" in paragraphs else _add(doc, "ARTIFACTS:", data, True)

    if kind == "warrant":
        limited = (evidence.get("time_frame") or "").casefold() == "yes" or bool(data.get("Time_Frame_Start") and data.get("Time_Frame_End"))
        if case_agent:
            use("one_ca_limited" if limited else "one_ca")
            use("two_ca")
        else:
            use("one_aa")
            use("two_aa")
        if processing:
            use("three_ca")
            reported = {"axiom" if name == "examine" else name for name in processing}
            use("four_ca_multi" if len(reported) > 1 else "four_ca")
        else:
            use("three_b")
        # Old SW Data Review: the ARTIFACTS: header and list only when AXIOM was used.
        if axiom:
            _add(doc, "ARTIFACTS:", data, True)
            add_artifacts(placeholder=True)
        return doc

    if kind == "mobile_portable":
        use("one_a")
        use("two")
        authority(skip_sw_for_case_agent=False)
        if airplane_known:
            use("three_a" if airplane else "three_b")
        else:
            doc.skipped.append("Airplane mode is blank, so the airplane-mode paragraph was left out.")
        use("four")
        use("five", heading=True)
        if no_extract:
            use("Paragraph_NoExtract")
            return doc
        extraction_paragraphs("six")
        if axiom and "cellebrite" in processing:
            use("seven_both")
        elif axiom:
            use("seven_axiom")
        elif "cellebrite" in processing:
            use("seven_cellebrite")
        # NEW-56 (1.0.10): X-Ways gets its own 'loaded into' paragraph, after the Axiom / Cellebrite one.
        if "xways" in processing:
            use("seven_xways_also" if axiom or "cellebrite" in processing else "seven_xways")
        if processing:
            use("eight")
        use("nine")
        use("ten")
        return doc

    if kind == "mobile_full":
        use("one_a" if case_agent else "one_b")
        if airplane_known:
            use("two_a" if airplane else "two_b")
        else:
            doc.skipped.append("Airplane mode is blank, so the airplane-mode paragraph was left out.")
        authority(skip_sw_for_case_agent=True)
        use("three_b" if case_agent else "three_a")
        use("four", heading=True)
        if no_extract:
            use("Paragraph_NoExtract")
            if no_evidence:
                use("nine", heading=True)
                use("Paragraph_NoEv")
            return doc
        extraction_paragraphs("five")
        use("six")
        if processing:
            use("seven", heading=True)
        if axiom and "cellebrite" in processing:
            use("eight_both")
        elif axiom:
            use("eight_axiom")
        elif "cellebrite" in processing:
            use("eight_cellebrite")
        # NEW-56 (1.0.10): an X-Ways processing paragraph whenever X-Ways is ticked: on its own, or after the Axiom /
        # Cellebrite paragraph; Griffeye ('Finally, ...') stays last, as in the other combinations.
        if "xways" in processing:
            use("eight_xways_also" if axiom or "cellebrite" in processing else "eight_xways")
        if "griffeye" in processing:
            use("griffeye_para")
        use("nine", heading=True)
        if no_evidence:
            use("Paragraph_NoEv")
            return doc
        use("ten")
        use("eleventeen")
        # NEW-52 (1.0.9): the AXIOM wording (twelveteen), the AXIOM DIGITAL REPORT section and the artifacts only when
        # Axiom is ticked, as the old PC Full exam did (the old Mobile Full exam wrote them for every tool). Without
        # Axiom the Findings end after eleventeen, the same as the old PC Full non-Axiom report.
        if axiom:
            use("twelveteen")
            use("thirteen", heading=True)
            use("fourteen")
            use("fifteen")
            use("sixteen")
            artifacts_header()
            add_artifacts(placeholder=True)
        elif artifacts:
            doc.skipped.append(f"Axiom is not ticked in Forensic exam info, so the AXIOM DIGITAL REPORT section and the {len(artifacts)} selected artifact(s) were left out.")
        # NEW-76 (1.0.15): the CELLEBRITE DIGITAL REPORT section, after the AXIOM one, when Cellebrite is ticked and a
        # Cellebrite report was read (Forensic exam info > Read Cellebrite report) with artifact types ticked.
        cb_artifacts = [name for name in (options.get("cellebrite_artifacts") or []) if name]
        if cb_artifacts and "cellebrite" in processing:
            use("twelveteen_cellebrite_also" if axiom else "twelveteen_cellebrite")
            use("thirteen_cellebrite", heading=True)
            use("fourteen_cellebrite")
            use("fifteen_cellebrite")
            use("sixteen_cellebrite")
            artifacts_header()
            _single_space(doc.add_paragraph(""))
            write_cellebrite_artifacts(doc, cb_artifacts, options.get("cellebrite_counts") or {}, options.get("cellebrite_tags") or {})
        elif cb_artifacts:
            doc.skipped.append(f"Cellebrite is not ticked in Forensic exam info, so the CELLEBRITE DIGITAL REPORT section and the {len(cb_artifacts)} selected Cellebrite artifact type(s) were left out.")
        return doc

    prefix = f"one_b_{device_key}"
    if case_agent and f"one_a_{device_key}" in paragraphs:
        prefix = f"one_a_{device_key}"
    use(prefix)
    if kind == "pc_portable":
        authority(skip_sw_for_case_agent=False)
        use("three_a")
    else:
        authority(skip_sw_for_case_agent=True)
        use("three_b" if case_agent else "three_a")
    use("four", heading=True)
    if no_extract:
        use("Paragraph_NoExtract")
        if no_evidence and kind == "pc_full":
            use("nine", heading=True)
            use("Paragraph_NoEv")
        return doc
    use({"tx1": "five_tx1", "ftk": "five_ftk", "xways": "five_xways", "dc": "five_dc"}.get(tool, "five_ftk"))
    use("six")
    if kind == "pc_portable":
        if processing:
            use("seven", heading=True)
            use("eight")
            use("nine")
        use("ten")
        return doc
    if processing:
        use("seven", heading=True)
        use("eight")
    if "griffeye" in processing:
        use("griffeye_para")
    use("nine", heading=True)
    if no_evidence:
        use("Paragraph_NoEv")
        return doc
    use("ten")
    use("eleventeen")
    if axiom:
        use("twelveteen")
        use("thirteen", heading=True)
        use("fourteen")
        use("fifteen")
        use("sixteen")
        artifacts_header()
        add_artifacts(placeholder=True)
    return doc


def _other_authority(legal) -> str:
    text = (legal or "").strip()
    return text if text and not any(word in text.casefold() for word in ("consent", "sw", "warrant", "implied", "parole")) else ""


def replacement_map(data: dict, evidence: dict, acquisition: dict, options: dict, settings: dict) -> dict:
    officer = " ".join(part for part in (data.get("Request_Title"), data.get("Request_Officer")) if part)
    examiner = " ".join(part for part in (data.get("Examiner_Title"), data.get("Examiner_Name")) if part)
    version = data.get("tool_version") or ""
    tool = data.get("tool")
    processing = set(data.get("processing") or [])
    device_type = (evidence.get("device_type") or "").strip()
    storage_other = device_type if (evidence.get("evidence_type") or "").casefold() == "storage device" and device_type and device_type.casefold() not in STORAGE_TYPES and device_type.casefold() != "other" else ""
    values = {
        "PY_DFR": data.get("DFR_Num", ""),
        "PY_CASENUMBER": data.get("Case_Number", ""),
        "PY_EVIDENCE": data.get("evidence_ID", ""),
        "PY_INTAKEDATE": _mdy(data.get("Intake_Date")),
        "PY_REQDATE": data.get("Request_Date", ""),
        "PY_OWNER": data.get("Device_Owner", ""),
        "PY_REQAGENCY": data.get("Request_Agency", ""),
        "PY_REQOFF": officer,
        # NEW-37: 'Other: ____' is a text control in all the templates; it names the authority (e.g. Preserved GK)
        "PY_AUTHOTHER": _other_authority(evidence.get("legal")),
        "PY_EXAMINER": examiner,
        "PY_IMAGEDATE": data.get("formatted_date", ""),
        "PY_MAN": evidence.get("brand") or "",
        "PY_MOD": evidence.get("model") or "",
        "PY_DEVMAKE": evidence.get("brand") or "",
        "PY_DEVMODEL": evidence.get("model") or "",
        "PY_COLOR": evidence.get("color") or "",
        "PY_PHONE": evidence.get("phone_number") or "",
        "PY_SERIAL": evidence.get("unique_id") or "",
        "PY_PCSERIAL": evidence.get("unique_id") or "",
        "PY_IMEI": evidence.get("imei") or "",
        "PY_CAPACITY": _capacity(evidence),
        "PY_DEVNAME": evidence.get("display_name") or "",
        "PY_ACCOUNT": evidence.get("account_id") or "",
        "PY_ICCID": evidence.get("iccid") or "",
        "PY_PASSCODE": evidence.get("password") or "",
        "PY_CARRIER": evidence.get("carrier") or options.get("carrier") or "",
        "PY_OS": evidence.get("os_version") or options.get("os_version") or "",
        "PY_OSVERSION": evidence.get("os_version") or options.get("os_version") or "",
        "PY_HDMAKE": evidence.get("hd_make") or "",
        "PY_HDMODEL": evidence.get("hd_model") or "",
        "PY_HDSERIAL": evidence.get("hd_serial") or "",
        "PY_LIMITSTART": data.get("Time_Frame_Start", ""),
        "PY_LIMITEND": data.get("Time_Frame_End", ""),
        "PY_SERVEDATE": data.get("Warrant_Service_Date", ""),
        "PY_RETURNDATE": data.get("Data_Return_Date", ""),
        "PY_PROVIDER": data.get("Service_Provider", ""),
        "PY_ACCOUNTID": data.get("Account_Identifier", ""),
        "PY_DATASIZE": data.get("Data_Size", ""),
        # NEW-36: UFED (extraction) and Physical Analyzer (processing) are separate versions; PA no longer fills PY_CBVER.
        # NEW-68: with a GrayKey and a Cellebrite extraction, each version box gets its own tool's version.
        "PY_CBVER": version if tool == "cellebrite" else (data.get("tool_versions") or {}).get("cellebrite", ""),
        "PY_CELLEBRITEPA": options.get("cellebrite_version") or "" if "cellebrite" in processing else "",
        "PY_GRIFFEYEVER": options.get("griffeye_version") or "" if "griffeye" in processing else "",
        "PY_GKVER": version if tool == "graykey" else (data.get("tool_versions") or {}).get("graykey") or options.get("graykey_version") or "",
        # PY_XWVER sits in both the extraction and the processing row of the Computer and Storage templates: the first
        # copy gets the X-Ways extraction version, the second the X-Ways processing version (see fill_document).
        "PY_XWVER": [version if tool == "xways" else "", options.get("xways_version") or "" if "xways" in processing else ""],
        "PY_XWPROVER": options.get("xways_version") or "" if "xways" in processing else "",
        "PY_TYPEOTHER2": storage_other,
        "PY_FTKVER": version if tool == "ftk" else "",
        "PY_TX1VER": version if tool == "tx1" else "",
        "PY_DCVER": version if tool == "dc" else "",
        "PY_EXAMINEVER": options.get("examine_version") or "" if ("examine" in processing or "axiom" in processing) else "",
        "PY_NOTES": options.get("notes") or "",
        "PY_ACQUIRE": options.get("acquire_note") or "",
    }
    return values


def _yes_no(value) -> tuple[bool, bool]:
    text = str(value or "").strip().casefold()
    return text == "yes", text == "no"


def checkbox_states(evidence: dict, options: dict, data: dict) -> dict:
    legal = (evidence.get("legal") or "").casefold()
    limited = (evidence.get("time_frame") or options.get("time_frame") or "").casefold() == "yes"
    airplane = (evidence.get("airplane") or options.get("airplane") or "").casefold()
    tool = data.get("tool")
    processing = set(data.get("processing") or [])
    states = {
        "PY_AUTHCONSENT": "consent" in legal and "implied" not in legal,
        "PY_AUTHSW": "sw" in legal or "warrant" in legal,
        "PY_AUTHIMPLIED": "implied" in legal,
        "PY_AUTHPAROLE": "parole" in legal,
        "PY_AUTHOTHER": bool(legal) and not any(word in legal for word in ("consent", "sw", "warrant", "implied", "parole")),
        "PY_TIMEFRAMEYES": limited,
        "PY_TIMEFRAMENO": not limited,
        "PY_AIRPLANEYES": airplane == "yes",
        "PY_AIRPLANENO": airplane == "no",
        # NEW-36: PY_CBYES is the Cellebrite PA "Forensic Processing" box (the UFED extraction has no tagged box).
        "PY_CBYES": "cellebrite" in processing,
        "PY_XWYES": tool == "xways",
        "PY_FTKYES": tool == "ftk",
        "PY_TX1YES": tool == "tx1",
        "PY_DCYES": tool == "dc",
        "PY_XWPROYES": "xways" in processing,
        "PY_EXAMINEYES": "examine" in processing,
        "PY_GRIFFEYEYES": "griffeye" in processing,
        "PY_CELLEBRITEYES": "cellebrite" in processing or tool == "cellebrite" or any(run["tool"] == "cellebrite" for run in data.get("extractions") or []),
        "PY_MANUAL": bool(options.get("manual_only")),
    }
    # NEW-36: memory card / SIM (blank stays blank), device condition, device type and CVIP Submission boxes.
    states["PY_MEMCARDYES"], states["PY_MEMCARDNO"] = _yes_no(evidence.get("memory_card"))
    states["PY_SIMYES"], states["PY_SIMNO"] = _yes_no(evidence.get("sim_card"))
    condition = (evidence.get("condition") or "").strip().casefold()
    for label, tag in CONDITIONS.items():
        states[tag] = condition == label.casefold()
    kind = (evidence.get("evidence_type") or "").casefold()
    device_type = (evidence.get("device_type") or "").strip().casefold()
    states["PY_TYPELAPTOP"] = kind == "cpu" and device_type == "laptop"
    states["PY_TYPEDESKTOP"] = kind == "cpu" and device_type == "desktop"
    for name, tag in STORAGE_TYPES.items():
        states[tag] = kind == "storage device" and device_type == name
    states["PY_TYPEOTHER"] = kind == "storage device" and bool(device_type) and device_type not in STORAGE_TYPES
    cvip = (evidence.get("cvip") or "").casefold()  # "done", "open" (ICAC case, task not done yet) or "none" (no CVIP task)
    states["PY_CVIPYES"] = cvip == "done"
    states["PY_CVIPNO"] = cvip == "none"
    for key, value in (options.get("checks") or {}).items():
        if str(key).startswith("PY_"):
            states[key] = bool(value)
    return states


def _sdt_attr(element, name: str) -> str:
    if element is None:
        return ""
    return (element.get(f"{{{W_NS}}}{name}") or element.get(f"{{{W14_NS}}}{name}") or element.get(name) or "").strip()


def _sdt_tag(sdt) -> str:
    props = sdt.find(f"{{{W_NS}}}sdtPr")
    if props is None:
        return ""
    tag = props.find(f"{{{W_NS}}}tag")
    value = _sdt_attr(tag, "val")
    if value:
        return value
    return _sdt_attr(props.find(f"{{{W_NS}}}alias"), "val")


def _clear_placeholder(sdt) -> None:
    props = sdt.find(f"{{{W_NS}}}sdtPr")
    if props is not None:
        for child in list(props):
            if child.tag.endswith("showingPlcHdr"):
                props.remove(child)
    content = sdt.find(f"{{{W_NS}}}sdtContent")
    if content is None:
        return
    for run in content.iter(f"{{{W_NS}}}r"):
        rpr = run.find(f"{{{W_NS}}}rPr")
        if rpr is None:
            continue
        for child in list(rpr):
            tag = child.tag.split("}")[-1]
            if tag == "rStyle" and (child.get(f"{{{W_NS}}}val") or "").casefold() in {"placeholdertext", "placeholder text"}:
                rpr.remove(child)


def _set_text(container, text: str) -> None:
    nodes = list(container.iter(f"{{{W_NS}}}t"))
    if not nodes:
        paragraph = container.find(f"{{{W_NS}}}p")
        if paragraph is None:
            paragraph = OxmlElement("w:p")
            container.append(paragraph)
        run = OxmlElement("w:r")
        node = OxmlElement("w:t")
        node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        node.text = text
        run.append(node)
        paragraph.append(run)
        return
    nodes[0].text = text
    if text:
        nodes[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for extra in nodes[1:]:
        extra.text = ""


def _checkbox(sdt, checked: bool) -> bool:
    box = sdt.find(f".//{{{W14_NS}}}checkbox")
    if box is None:
        return False
    flag = box.find(f"{{{W14_NS}}}checked")
    if flag is None:
        flag = etree.SubElement(box, f"{{{W14_NS}}}checked")
    flag.set(f"{{{W14_NS}}}val", "1" if checked else "0")
    content = sdt.find(f"{{{W_NS}}}sdtContent")
    if content is not None:
        for node in content.iter(f"{{{W_NS}}}t"):
            node.text = "☒" if checked else "☐"
    return True


def _fill_block(sdt, narrative: Document) -> None:
    content = sdt.find(f"{{{W_NS}}}sdtContent")
    if content is None:
        return
    _clear_placeholder(sdt)
    for child in list(content):
        if child.tag == f"{{{W_NS}}}p":
            content.remove(child)
    paragraphs = list(narrative.paragraphs)
    if len(paragraphs) > 1 and not (paragraphs[0].text or "").strip() and not paragraphs[0].runs:
        paragraphs = paragraphs[1:]
    if not paragraphs:
        _set_text(content, "")
        return
    for paragraph in paragraphs:
        _single_space(paragraph)
        content.append(deepcopy(paragraph._element))


def _parts(doc: Document):
    yield doc.element
    for section in doc.sections:
        for part in (section.header, section.footer):
            element = getattr(part, "_element", None)
            if element is not None:
                yield element


_UNIT_RE = re.compile(r"\b(KB|MB|GB|TB)\s*$", re.I)


def _date_control(sdt, text: str) -> None:
    """NEW-36: a date-picker content control. A real date sets its stored date too; anything else (e.g. '64 GB' in the
    Storage template's CAPACITY box, which is a date picker) turns the control into a plain text control, so Word
    never offers a calendar for it."""
    props = sdt.find(f"{{{W_NS}}}sdtPr")
    picker = props.find(f"{{{W_NS}}}date") if props is not None else None
    if picker is None:
        return
    parsed = None
    for pattern in ("%A, %B %d, %Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text.strip(), pattern)
            break
        except ValueError:
            continue
    if parsed is not None:
        picker.set(f"{{{W_NS}}}fullDate", parsed.strftime("%Y-%m-%dT00:00:00Z"))
    elif text.strip():
        props.replace(picker, OxmlElement("w:text"))


def _drop_literal_unit(sdt, text: str) -> None:
    """NEW-36: the SW Return template has ' GB' typed after PY_DATASIZE. The value already carries its unit
    ('2.5 GB', '1 TB'), so that literal is removed instead of printing 'GB GB'."""
    if not _UNIT_RE.search(text or ""):
        return
    node = sdt.getnext()
    while node is not None:
        texts = list(node.iter(f"{{{W_NS}}}t"))
        joined = "".join(t.text or "" for t in texts)
        if joined.strip():
            match = re.match(r"^(\s*)(KB|MB|GB|TB)\b", joined, re.I)
            if match:
                remaining = len(match.group(0))
                for t in texts:
                    take = min(remaining, len(t.text or ""))
                    t.text = (t.text or "")[take:]
                    remaining -= take
                    if remaining <= 0:
                        break
            return
        node = node.getnext()


def fill_document(template: Path, values: dict, checks: dict, narrative: Document, photos: dict | None = None) -> bytes:
    doc = Document(str(template))
    lookup = {key.casefold(): value for key, value in values.items()}
    boxes = {key.casefold(): bool(value) for key, value in checks.items()}
    seen: dict[str, int] = {}
    for root in _parts(doc):
        for sdt in root.iter(f"{{{W_NS}}}sdt"):
            name = _sdt_tag(sdt)
            if not name:
                continue
            folded = name.casefold()
            if sdt.find(f".//{{{W14_NS}}}checkbox") is not None:
                if folded in boxes:
                    _clear_placeholder(sdt)
                    _checkbox(sdt, boxes[folded])
                continue
            if folded not in lookup and folded != "py_text":
                continue
            _clear_placeholder(sdt)
            if folded == "py_text":
                _fill_block(sdt, narrative)
            elif folded == "py_acquire":
                # NEW-139 (1.0.32): the imaging log is pasted as it is, one Word paragraph per log line (blank lines and
                # indentation kept). Not through _add: a log is not paragraph text ({tokens}, a/an and short capitals
                # lines are left alone).
                note = Document()
                _add_verbatim(note, str(lookup.get(folded) or ""))
                _fill_block(sdt, note)
            elif folded in BLOCK_TAGS:
                note = Document()
                _add(note, str(lookup.get(folded) or ""), {})
                _fill_block(sdt, note)
            else:
                value = lookup.get(folded)
                if isinstance(value, (list, tuple)):
                    # NEW-36: a tag used more than once gets one value per copy, in document order (PY_XWVER).
                    index = seen.get(folded, 0)
                    seen[folded] = index + 1
                    value = value[index] if index < len(value) else (value[-1] if value else "")
                text = str(value or "")
                content = sdt.find(f"{{{W_NS}}}sdtContent")
                if content is not None:
                    _set_text(content, text)
                _date_control(sdt, text)
                if folded == "py_datasize":
                    _drop_literal_unit(sdt, text)
            # NEW-69: whatever the template's placeholder run or the docDefaults say (Calibri via minorHAnsi), the
            # text DFR Manager writes into a control is Arial. Only the filled control's content is touched.
            arial_content(sdt.find(f"{{{W_NS}}}sdtContent"))
    # NEW-51: the artifact titles become one numbered, indented Word list ("1) IOS DEVICE INFORMATION"), as the old
    # DFR Report Writer did after filling the template (report_common.apply_template_fields).
    apply_artifact_list_numbering(doc)
    # NEW-58: the chosen device photos into PY_PHOTO1..4 (fit to the box); boxes without a photo print blank.
    apply_photos(doc, photos or {})
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def preview_payload(kind: str, case: dict, evidence: dict, acquisition: dict, options: dict, settings: dict) -> dict:
    data = token_data(case, evidence, acquisition or {}, options, settings)
    narrative = build_narrative(kind, data, evidence, options)
    text = "\n\n".join(paragraph.text for paragraph in narrative.paragraphs if paragraph.text)
    values = replacement_map(data, evidence, acquisition or {}, options, settings)
    return {"values": values, "narrative": text, "checks": checkbox_states(evidence, options, data)}


def sw_suspect(evidence: dict, case: dict | None = None) -> str:
    """NEW-72: the suspect an SW Data item is named for: the item's Owner (the account owner), else the case's
    Suspect Name."""
    return ((evidence or {}).get("owner") or (case or {}).get("suspect_name") or "").strip()


def name_first_last(name: str) -> str:
    """NEW-75 (1.0.14): a person's name as it is shown in a report file name, First Last. 'Doe, John' -> 'John Doe',
    'Doe, John A.' -> 'John A. Doe', 'Doe, John, Jr.' -> 'John Doe Jr.'. A name without a comma is kept as typed.
    Several people separated by ';' or '&' are each turned round ('Doe, John; Roe, Jane' -> 'John Doe; Jane Roe')."""
    def one(text: str) -> str:
        parts = [piece.strip() for piece in text.split(",")]
        if len(parts) == 1:
            return text.strip()
        if len(parts) == 2:
            last, first = parts
            return " ".join(piece for piece in (first, last) if piece)
        if len(parts) == 3:
            last, first, suffix = parts
            return " ".join(piece for piece in (first, last, suffix) if piece)
        return text.strip()  # an unusual list of commas: keep it as typed
    pieces = re.split(r"(\s*[;&]\s*)", str(name or ""))
    return re.sub(r"\s+", " ", "".join(one(piece) if index % 2 == 0 else piece for index, piece in enumerate(pieces))).strip()


def suggested_warrant_filename(dfr_number: str, provider: str = "", account_id: str = "", suspect: str = "") -> str:
    """NEW-64: the old DFR Report Writer's warrant / SW Data name, '(DFR #) - (Provider) (AccountID) Return.docx'
    (report_common.suggested_warrant_filename), without stray separators when a part is missing.
    NEW-72 (1.0.14): with the suspect name too, '(DFR #) - (Suspect) - (Provider) (AccountID) Return.docx'.
    NEW-75 (1.0.14): the suspect is written First Last ('Doe, John' -> 'John Doe')."""
    def part(value):
        return re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*]', "", value or "")).strip()
    dfr, provider, account_id, suspect = part(dfr_number), part(provider), part(account_id), part(name_first_last(suspect))
    detail = " ".join(piece for piece in (provider, f"({account_id})" if account_id else "") if piece).strip()
    detail = " - ".join(piece for piece in (suspect, detail) if piece)
    if dfr and detail:
        base = f"{dfr} - {detail} Return"
    elif dfr:
        base = f"{dfr} - Return"
    elif detail:
        base = f"{detail} Return"
    else:
        base = "DFR_Warrant_Return"
    return f"{base}.docx"


def write_report(template: Path, kind: str, case: dict, evidence: dict, acquisition: dict, options: dict, settings: dict) -> tuple[bytes, str]:
    if not template.is_file():
        fallback = bundled_dir() / OFFICIAL.get(kind, "DFR Mobile.docx")
        template = fallback if fallback.is_file() else template
    if not template.is_file():
        raise ValueError("Choose a template from the DFR Templates folder")
    data = token_data(case, evidence, acquisition or {}, options, settings)
    narrative = build_narrative(kind, data, evidence, options)
    values = {key: (["" if part is None else str(part) for part in value] if isinstance(value, list) else "" if value is None else str(value))
              for key, value in replacement_map(data, evidence, acquisition or {}, options, settings).items()}
    payload = fill_document(template, values, checkbox_states(evidence, options, data), narrative, options.get("photo_paths") or {})
    LAST_WARNINGS[:] = [f"Narrative paragraph '{key}' is missing for {kind}." for key in getattr(narrative, "missing_keys", [])]
    LAST_WARNINGS.extend(getattr(narrative, "skipped", []))
    blanks = getattr(narrative, "blank_tokens", [])
    if blanks:
        LAST_WARNINGS.append("These fields were blank, so the narrative has gaps: " + ", ".join(blanks) + ".")
    owner = re.sub(r'[<>:"/\\|?*]', "", name_first_last(data.get("Device_Owner") or "") or "Owner").strip() or "Owner"  # NEW-75: First Last
    model = re.sub(r'[<>:"/\\|?*]', "", data.get("Device_Model") or evidence.get("model") or "Device").strip() or "Device"
    dfr = re.sub(r'[<>:"/\\|?*]', "", data.get("DFR_Num") or "DFR").strip() or "DFR"
    filename = f"{dfr} - {owner} {model}.docx"
    if kind == "warrant" or evidence.get("evidence_type") == "SW Data":  # NEW-64: provider / account, as the old writer
        filename = suggested_warrant_filename(data.get("DFR_Num") or evidence.get("evidence_number") or "", data.get("Service_Provider") or "", data.get("Account_Identifier") or "", sw_suspect(evidence, case))
    return payload, re.sub(r"\s+", " ", filename).strip()
