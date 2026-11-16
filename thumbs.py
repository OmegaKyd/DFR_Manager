"""NEW-46: small cached thumbnails of image files (Files tab thumbnail view and the photos of an evidence item).

Made offline with Pillow (already bundled with the desk through reportlab), 256 px on the long side, saved as JPEG in
the app data folder (thumbs/), never in the vault or a case folder. The cache key is the file's path, size and modified
time, so a changed or renamed file gets a fresh thumbnail. A file Pillow cannot read (HEIC without a plugin, a damaged
image, a non-image) gets no thumbnail and the page shows a file-type icon instead."""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

THUMB_SIZE = 256
CACHE_LIMIT = 4000          # thumbnails kept; the oldest are dropped past this
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff"}
# Shown full size inline in the page; everything else (HEIC, TIFF) opens in the Windows viewer instead.
BROWSER_IMAGES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".bmp": "image/bmp", ".webp": "image/webp"}
MAX_SOURCE_BYTES = 200 * 1024 * 1024
_LOCK = threading.Lock()

try:  # Pillow ships with reportlab; without it the page falls back to icons
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 120_000_000  # a huge picture is refused (DecompressionBombError) instead of eating memory
    HAVE_PIL = True
except Exception:  # pragma: no cover - only without Pillow
    HAVE_PIL = False


def is_image(name: str) -> bool:
    return Path(name or "").suffix.lower() in IMAGE_EXTS


def cache_key(path: Path) -> str:
    stat = path.stat()
    raw = f"{os.path.normcase(str(path))}|{stat.st_size}|{stat.st_mtime_ns}|{THUMB_SIZE}"
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:32]


def _prune(folder: Path) -> None:
    files = sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
    for old in files[: max(0, len(files) - CACHE_LIMIT)]:
        try:
            old.unlink()
        except OSError:
            pass


def forget(source: Path, cache_dir: Path) -> None:
    """Drop the cached thumbnail of a file that is about to be deleted."""
    try:
        (cache_dir / f"{cache_key(Path(source))}.jpg").unlink(missing_ok=True)
    except OSError:
        pass


def thumbnail(source: Path, cache_dir: Path) -> Path | None:
    """The cached JPEG thumbnail of an image file, made on first use; None when it cannot be made."""
    source = Path(source)
    part = None
    if not HAVE_PIL or not is_image(source.name) or not source.is_file():
        return None
    try:
        if source.stat().st_size > MAX_SOURCE_BYTES:
            return None
        cache_dir.mkdir(parents=True, exist_ok=True)
        target = cache_dir / f"{cache_key(source)}.jpg"
        if target.is_file() and target.stat().st_size:
            return target
        with Image.open(source) as image:
            image.draft("RGB", (THUMB_SIZE * 2, THUMB_SIZE * 2))  # JPEG: decode at a reduced scale (fast for big photos)
            image.seek(0)
            image = ImageOps.exif_transpose(image)
            image.thumbnail((THUMB_SIZE, THUMB_SIZE))
            if image.mode not in ("RGB", "L"):
                background = Image.new("RGB", image.size, (255, 255, 255))
                rgba = image.convert("RGBA")
                background.paste(rgba, mask=rgba.split()[-1])
                image = background
            part = target.with_suffix(f".{os.getpid()}.{threading.get_ident()}.part")
            image.save(part, "JPEG", quality=82, optimize=True)
        os.replace(part, target)
        with _LOCK:
            if sum(1 for _ in cache_dir.glob("*.jpg")) > CACHE_LIMIT:
                _prune(cache_dir)
        return target
    except Exception:
        if part is not None:
            try:
                part.unlink()
            except OSError:
                pass
        return None


# NEW-59: Chrome attaches a dragged <img> as a file (named after its URL, e.g. 'thumb.jpg'), so a thumbnail dragged
# within the page could come back as an upload. These tell such a copy from a real photo: it is a small JPEG of at most
# THUMB_SIZE px on its long side whose pixels are the thumbnail of another picture.
PREVIEW_MAX_BYTES = 400 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def looks_like_preview(path: Path) -> bool:
    """A JPEG of at most THUMB_SIZE px on its long side (what /api/files/<id>/thumb serves)."""
    path = Path(path)
    if not HAVE_PIL:
        return False
    try:
        if not path.is_file() or path.stat().st_size > PREVIEW_MAX_BYTES:
            return False
        with path.open("rb") as handle:
            if handle.read(3) != b"\xff\xd8\xff":
                return False
        with Image.open(path) as image:
            return image.format == "JPEG" and max(image.size) <= THUMB_SIZE
    except Exception:
        return False


def is_preview_of(candidate: Path, source: Path, cache_dir: Path, tolerance: float = 4.0) -> bool:
    """True when candidate is the thumbnail of source: byte-identical to the thumbnail served for it, or (a thumbnail
    made by another Pillow build) the same size with a mean pixel difference of at most `tolerance` (0-255)."""
    candidate, source = Path(candidate), Path(source)
    if not looks_like_preview(candidate) or not source.is_file():
        return False
    try:
        if os.path.samefile(candidate, source):
            return False
    except OSError:
        pass
    made = thumbnail(source, cache_dir)
    if made is None:
        return False
    try:
        if made.stat().st_size == candidate.stat().st_size and _sha256(made) == _sha256(candidate):
            return True
        from PIL import ImageChops, ImageStat
        with Image.open(made) as left, Image.open(candidate) as right:
            if abs(left.size[0] - right.size[0]) > 1 or abs(left.size[1] - right.size[1]) > 1:
                return False
            a = left.convert("RGB")
            b = right.convert("RGB").resize(a.size)
            mean = ImageStat.Stat(ImageChops.difference(a, b)).mean
            return sum(mean) / len(mean) <= tolerance
    except Exception:
        return False
