"""NEW-30: 'Export stats file' (.dfrstats) for the offline DFR Supervisor Hub.

One UTF-8 JSON file per export. Per case it carries exactly: examiner, crime, request month (YYYY-MM, never the day),
request agency, status, ICAC / Non-ICAC, the number of completed CVIP Submission tasks, and per device: type, make,
model, volume and scale. The case number and DFR numbers come along only so the hub can match duplicates and updates.
Nothing else leaves: no suspect/owner/officer names, notes, serials, IMEIs, passcodes, evidence hashes, vault files,
Submission IDs or full dates.

Envelope: format "dfrstats", version 1, a random export id, the desk's stable random desk id, examiner name, desk
agency, exported-at time (UTC), record count, one content hash per record, and integrity.sha256 over the canonical
payload (detects a damaged file). Files are not signed for now; a later version may add an optional
integrity.signature field, which older hubs ignore.
"""
import hashlib
import json
import uuid
from datetime import datetime, timezone

FORMAT = "dfrstats"
VERSION = 1
DEVICE_TYPES = {"Etech": "Etech", "CPU": "CPU", "Storage Device": "Storage Device", "Loose Drive": "Storage Device", "SW Data": "SW Data"}
SCALE_TO_GB = {"MB": 1 / 1024, "GB": 1.0, "TB": 1024.0}


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _status(value) -> str:
    """NEW-50 (1.0.8): 'On hold' is retired (migration 15 makes those cases Open); a stats file never carries it."""
    text = str(value or "")
    return "Open" if " ".join(text.split()).casefold() in {"on hold", "on-hold", "onhold", "hold"} else text


def _volume(conn, item):
    """Same rule as the desk's stats: a CPU with no volume of its own counts its drives."""
    volume = str(item["volume"] or "").strip()
    if volume or item["evidence_type"] != "CPU":
        return volume, (item["scale"] or "GB") if volume else ""
    total = 0.0
    for drive in conn.execute("SELECT volume, scale FROM drives WHERE evidence_id = ?", (item["id"],)):
        try:
            total += float(str(drive["volume"] or "").replace(",", "")) * SCALE_TO_GB.get(drive["scale"] or "GB", 1.0)
        except ValueError:
            pass
    return (f"{total:.2f}".rstrip("0").rstrip(".") if total else ""), ("GB" if total else "")


def records(conn, default_examiner: str) -> list:
    out = []
    for case in conn.execute("SELECT * FROM cases ORDER BY id").fetchall():
        devices = []
        for item in conn.execute("SELECT * FROM evidence WHERE case_id = ? ORDER BY id", (case["id"],)).fetchall():
            volume, scale = _volume(conn, item)
            make, model = item["make"] or "", item["model"] or ""
            if (item["evidence_type"] or "") == "SW Data":
                # NEW-36: a search-warrant return is reported by its service provider only; the account never leaves the desk.
                make, model = item["provider"] or "", ""
            devices.append({"dfr_number": item["evidence_number"] or "", "type": DEVICE_TYPES.get(item["evidence_type"] or "", "Other"),
                            "make": make, "model": model, "volume": volume, "scale": scale})
        cvip = conn.execute("SELECT count(*) FROM tasks WHERE case_id = ? AND auto_key = 'cvip' AND done = 1", (case["id"],)).fetchone()[0]
        rec = {"case_number": case["case_number"] or "", "examiner": case["examiner"] or default_examiner, "crime": case["crime"] or "",
               "request_month": (case["request_date"] or "")[:7], "request_agency": case["request_agency"] or "", "status": _status(case["status"]),
               "icac": "ICAC" if (case["icac"] or "") == "Yes" else "Non-ICAC", "cvip_completed": int(cvip), "devices": devices}
        rec["content_hash"] = hashlib.sha256(canonical(rec)).hexdigest()
        out.append(rec)
    return out


def build(conn, desk_id: str, examiner: str, agency: str, now=None) -> dict:
    recs = records(conn, examiner)
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    payload = {"format": FORMAT, "version": VERSION, "export_id": str(uuid.uuid4()), "desk_id": desk_id, "examiner": examiner,
               "agency": agency, "exported_at": stamp, "record_count": len(recs), "records": recs}
    return dict(payload, integrity={"algorithm": "sha256", "sha256": hashlib.sha256(canonical(payload)).hexdigest()})


def dumps(doc: dict) -> bytes:
    return json.dumps(doc, indent=1, ensure_ascii=False).encode("utf-8")
