"""NEW-117 (1.0.27): how an evidence item is named on the custody forms (single transaction form, the cumulative custody
report and the custody dialogs of the desk): '[Color] Make Model (device type)' with a plain device type in place of the
category name (CPU, Storage Device, Etech), storage devices with their capacity ('PNY 32 GB (USB/thumb drive)'), the
device type alone when there is no make / model; and the 'Item #' (the agency's evidence number, else the row number).
No third-party imports."""
from __future__ import annotations

import re


# 'Make Model (device type)' with a plain device type instead of the category name (CPU, Storage Device, Etech); a
# storage device also gets its capacity: 'PNY 32 GB (USB/thumb drive)'. With no make / model: the device type alone.
STORAGE_FRIENDLY = {"loose hard drive": "hard drive", "external hard drive": "external hard drive", "usb flash drive": "USB/thumb drive",
                    "memory card": "memory card"}
CPU_FRIENDLY = {"laptop": "laptop", "desktop": "desktop", "loose os hard drive": "hard drive"}


def _plain_type(value: str) -> str:
    """A typed device type as it reads in a sentence (kept as typed when it has capitals beyond the first letter)."""
    value = " ".join(str(value or "").split())
    if not value:
        return ""
    words = value.split(" ")
    return " ".join(w.lower() if w[:1].isupper() and w[1:].islower() else w for w in words)


def friendly_type(item: dict) -> str:
    kind = str(item.get("evidence_type") or "").strip()
    sub = " ".join(str(item.get("device_type") or "").split())
    low = sub.lower()
    model = f"{item.get('make') or ''} {item.get('model') or ''}".lower()
    if kind == "Storage Device":
        if "ssd" in low or "solid state" in low or (low in ("", "loose hard drive") and re.search(r"\b(ssd|nvme|m\.2)\b", model)):
            return "SSD"
        if "thumb" in low or "flash" in low or low == "usb":
            return "USB/thumb drive"
        if "card" in low or re.search(r"\b(sd|microsd|sdhc|sdxc|cf)\b", low):
            return "memory card"
        if low in STORAGE_FRIENDLY:
            return STORAGE_FRIENDLY[low]
        return _plain_type(sub) if sub and low != "other" else "storage device"
    if kind == "CPU":
        if low in CPU_FRIENDLY:
            return CPU_FRIENDLY[low]
        if "laptop" in low or "notebook" in low or re.search(r"\b(macbook|laptop|notebook|thinkpad|latitude|chromebook)\b", model):
            return "laptop"
        if "desktop" in low or "tower" in low or re.search(r"\b(imac|optiplex|mac mini|mac pro)\b", model):
            return "desktop"
        return _plain_type(sub) if sub else "computer"
    if kind == "Etech":
        if "tablet" in low or re.search(r"\b(ipad|tab|tablet|galaxy tab|kindle|fire hd)\b", f"{low} {model}"):
            return "tablet"
        if "watch" in low or re.search(r"\bwatch\b", model):
            return "smart watch"
        if not low or "phone" in low or low in ("mobile", "mobile device", "cellular"):
            return "cell phone"
        return _plain_type(sub)
    if kind == "Other":
        return _plain_type(item.get("other_type") or sub) or "other item"
    if kind in ("Cell Phone", "Mobile Device"):
        return "cell phone"
    return _plain_type(sub or kind)


def capacity(item: dict) -> str:
    volume = " ".join(str(item.get("volume") or "").split())
    if not volume:
        return ""
    if re.search(r"[a-zA-Z]", volume):  # typed with its unit already ('32GB', '1 TB')
        return re.sub(r"(?<=\d)(?=[a-zA-Z])", " ", volume)
    return f"{volume} {str(item.get('scale') or 'GB').strip() or 'GB'}"


def device_description(item: dict) -> str:
    """NEW-117: '[Color] Make Model (device type)'; storage: '[Color] Make Model 32 GB (USB/thumb drive)'; the color
    (any item type) and the capacity only when entered; nothing left: the type alone."""
    kind = friendly_type(item)
    name = " ".join(" ".join(str(item.get(key) or "").split()) for key in ("color", "make", "model") if str(item.get(key) or "").strip())
    if item.get("evidence_type") == "Storage Device":
        name = " ".join(part for part in (name, capacity(item)) if part)
    return f"{name} ({kind})" if name and kind else (name or kind)


def item_number(item: dict, index: int) -> str:
    """NEW-117: the 'Item #' column: the agency's evidence number, the row number only when that is blank."""
    return str(item.get("agency_number") or "").strip() or str(index)


def custody_description(item: dict) -> str:
    """The Description cell: SW Data keeps its provider / account (NEW-64); devices use device_description."""
    if item.get("evidence_type") == "SW Data":
        device = " / ".join(part for part in (item.get("provider"), item.get("account_identifier")) if part)
        return " · ".join(part for part in ("SW Data", device) if part)
    return device_description(item) or "-"
