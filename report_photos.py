"""NEW-58 (1.0.11): the Write Report 'Device photos' step.

The official Mobile / Computer / Storage templates have four picture content controls on page 3 tagged PY_PHOTO1 ...
PY_PHOTO4 (3.65 x 3.65 in, a 2 x 2 grid). A chosen photo is put into its control at fit-to-box size: aspect ratio kept,
turned upright by its EXIF orientation, transparency flattened onto white, scaled down to at most 1600 px on the long
side and stored as JPEG (sharp in print, small .docx). A control left without a photo would print the template's pale
blue placeholder square, so its picture is swapped for a small plain white PNG stretched to the same size: the box prints
blank on the white cell and keeps the page layout, and the control is still there to add a picture by hand in Word. (A
transparent PNG was tried first: LibreOffice renders a stretched 1 x 1 transparent picture as a black square.) No
captions are written.

HEIC / HEIF photos (iPhone) are converted when the pillow-heif plugin is installed; otherwise they are refused with a
plain message (Pillow alone cannot read them)."""
from __future__ import annotations

import base64
import io
from pathlib import Path

PHOTO_TAGS = ("PY_PHOTO1", "PY_PHOTO2", "PY_PHOTO3", "PY_PHOTO4")
MAX_PX = 1600
JPEG_QUALITY = 85
HEIC_EXTS = {".heic", ".heif"}
# A plain white 8 x 8 PNG (opaque RGB): what an empty photo box shows - nothing on the white table cell.
BLANK_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR42mP8//8/AzbAxIADDE4JAFbUAw3/dxQWAAAAAElFTkSuQmCC")

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

try:
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 120_000_000
    HAVE_PIL = True
except Exception:  # pragma: no cover - Pillow ships with the desk
    HAVE_PIL = False

_HEIF = None


def heic_supported() -> bool:
    """True when HEIC / HEIF photos can be converted here (the optional pillow-heif plugin is installed)."""
    global _HEIF
    if _HEIF is None:
        try:
            from pillow_heif import register_heif_opener
            register_heif_opener()
            _HEIF = True
        except Exception:
            _HEIF = False
    return bool(_HEIF and HAVE_PIL)


class PhotoError(ValueError):
    """A photo that cannot be placed in the report (the message is shown to the examiner)."""


def fit(box_w: int, box_h: int, img_w: int, img_h: int) -> tuple[int, int]:
    """The largest size with the picture's aspect ratio that fits inside the box (EMU in, EMU out)."""
    if box_w <= 0 or box_h <= 0 or img_w <= 0 or img_h <= 0:
        raise ValueError("sizes must be positive")
    scale = min(box_w / img_w, box_h / img_h)
    return max(1, min(box_w, round(img_w * scale))), max(1, min(box_h, round(img_h * scale)))


def heic_message(name: str) -> str:
    return (f"{name} is a HEIC photo, which this computer cannot convert, so it can't be placed in the report. "
            "Save it as a JPEG (for example from the Photos app) and add that copy instead.")


def prepare(path: Path, max_px: int = MAX_PX) -> tuple[bytes, tuple[int, int]]:
    """The photo as report-ready JPEG bytes and its pixel size (upright, flattened on white, at most max_px)."""
    path = Path(path)
    if not HAVE_PIL:
        raise PhotoError(f"{path.name} can't be placed in the report: the picture library is missing.")
    if path.suffix.lower() in HEIC_EXTS and not heic_supported():
        raise PhotoError(heic_message(path.name))
    if not path.is_file():
        raise PhotoError(f"{path.name} is no longer in the item's folder (moved or deleted outside DFR Manager).")
    try:
        with Image.open(path) as opened:
            opened.seek(0)
            image = ImageOps.exif_transpose(opened)
            if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
                rgba = image.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.split()[-1])
                image = flat
            elif image.mode != "RGB":
                image = image.convert("RGB")
            image.thumbnail((max_px, max_px), Image.LANCZOS)
            out = io.BytesIO()
            image.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
            return out.getvalue(), image.size
    except PhotoError:
        raise
    except Exception as exc:
        if path.suffix.lower() in HEIC_EXTS:
            raise PhotoError(heic_message(path.name)) from exc
        raise PhotoError(f"{path.name} can't be placed in the report: it could not be read as a picture ({type(exc).__name__}).") from exc


def _tag(sdt) -> str:
    props = sdt.find(f"{{{W}}}sdtPr")
    tag = props.find(f"{{{W}}}tag") if props is not None else None
    return ((tag.get(f"{{{W}}}val") if tag is not None else "") or "").strip().upper()


def photo_controls(doc) -> dict:
    """PY_PHOTO1..4 picture content controls of the document body: tag -> sdt element (first of each)."""
    found = {}
    for sdt in doc.element.body.iter(f"{{{W}}}sdt"):
        props = sdt.find(f"{{{W}}}sdtPr")
        if props is None or props.find(f"{{{W}}}picture") is None:
            continue
        tag = _tag(sdt)
        if tag in PHOTO_TAGS and tag not in found and sdt.find(f".//{{{WP}}}inline") is not None:
            found[tag] = sdt
    return found


def template_photo_slots(path: Path) -> int:
    """How many of PY_PHOTO1..4 a template has as picture controls (0: no Device photos step)."""
    import re
    import zipfile
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml").decode("utf-8", "ignore")
    except (OSError, KeyError, zipfile.BadZipFile):
        return 0
    count = 0
    for tag in PHOTO_TAGS:
        match = re.search(r'<w:tag w:val="\s*%s\s*"/>' % tag, xml, re.I)
        if match:
            props_end = xml.find("</w:sdtPr>", match.end())
            if props_end > 0 and "<w:picture/>" in xml[match.end():props_end]:
                count += 1
    return count


def _set_picture(doc, sdt, data: bytes, size_px: tuple[int, int] | None, descr: str) -> tuple[int, int, int, int]:
    inline = sdt.find(f".//{{{WP}}}inline")
    extent = inline.find(f"{{{WP}}}extent")
    box_w, box_h = int(extent.get("cx")), int(extent.get("cy"))
    rid, _ = doc.part.get_or_add_image(io.BytesIO(data))
    cx, cy = fit(box_w, box_h, *size_px) if size_px else (box_w, box_h)
    extent.set("cx", str(cx))
    extent.set("cy", str(cy))
    xfrm_ext = inline.find(f".//{{{A}}}xfrm/{{{A}}}ext")
    if xfrm_ext is not None:
        xfrm_ext.set("cx", str(cx))
        xfrm_ext.set("cy", str(cy))
    blip = inline.find(f".//{{{A}}}blip")
    blip.set(f"{{{R}}}embed", rid)
    for element in (inline.find(f"{{{WP}}}docPr"), inline.find(f".//{{{PIC}}}cNvPr")):
        if element is not None:
            element.set("descr", descr)
    return box_w, box_h, cx, cy


def apply_photos(doc, photos: dict) -> list[dict]:
    """Put photos (tag -> file path) into their PY_PHOTO controls and blank every other PY_PHOTO control.
    Returns what was done per slot (for tests and the report warnings)."""
    controls = photo_controls(doc)
    done = []
    for tag in PHOTO_TAGS:
        sdt = controls.get(tag)
        if sdt is None:
            continue
        path = photos.get(tag)
        props = sdt.find(f"{{{W}}}sdtPr")
        if path:
            data, size = prepare(Path(path))
            box_w, box_h, cx, cy = _set_picture(doc, sdt, data, size, Path(path).name)
            for child in list(props):
                if child.tag == f"{{{W}}}showingPlcHdr":
                    props.remove(child)
            done.append({"tag": tag, "file": Path(path).name, "box": (box_w, box_h), "size": (cx, cy)})
        else:
            # Empty box: a white picture at the full box size (prints nothing, keeps the layout). The control stays
            # marked as showing its placeholder, so Word still treats it as empty (click it to insert a picture).
            box_w, box_h, _, _ = _set_picture(doc, sdt, BLANK_PNG, None, "")
            done.append({"tag": tag, "file": "", "box": (box_w, box_h), "size": (box_w, box_h)})
    return done
