# PyInstaller spec for DFR Manager (NEW-32: formerly "DFR Manager Beta"; output dist\DFR Manager.exe with the app icon).
# Builds a windowed exe. NEW-30/33: cases and settings live in %LOCALAPPDATA%\DFR Manager (never beside the exe),
# so the exe can run from the Desktop or Program Files and be replaced by a newer one without touching data.

import os

from PyInstaller.utils.hooks import collect_submodules

here = os.path.abspath(".")

datas = [
    (os.path.join(here, "web"), "web"),
    (os.path.join(here, "Templates"), "Templates"),
    (os.path.join(here, "magnet_artifacts.json"), "."),
    (os.path.join(here, "fonts"), "fonts"),  # DejaVu Sans for the chain of custody PDF
]

a = Analysis(
    [os.path.join(here, "server.py")],
    pathex=[here],
    binaries=[],
    datas=datas,
    hiddenimports=["upgrade_safety", "dfrstats", "openpyxl", "docx", "pypdf", "lxml", "lxml.etree", "reportlab", "custody_pdf", "item_pdf", "item_text", "win_picker", "thumbs", "report_photos", "cellebrite_report", "window_state", "PIL.Image", "PIL.ImageOps"] + collect_submodules("reportlab.pdfbase"),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # NEW-36: modules the desk never uses are left out so the exe (and its update package) stays small:
    # Pillow's AVIF plugin (4.3 MB; Pillow skips a missing plugin) and lxml's objectify/html/schematron (python-docx
    # and openpyxl use lxml.etree only).
    excludes=["pytest", "unittest", "PIL._avif", "PIL.AvifImagePlugin", "lxml.objectify", "lxml.html", "lxml.isoschematron", "lxml.cssselect"],
    noarchive=False,
)

# NEW-36: DFR_EXE_STORED=1 stores the exe's contents without zlib (a larger exe on disk) so that the LZMA-compressed
# update package (tools/build_update.py exe) compresses them once, far better than zlib. build-exe.bat leaves it off.
if os.environ.get("DFR_EXE_STORED") == "1":
    from PyInstaller.archive import writers as _writers
    _writers.ZlibArchiveWriter._COMPRESSION_LEVEL = 0
    _writers.CArchiveWriter._COMPRESSION_LEVEL = 0

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="DFR Manager",
    icon=os.path.join(here, "assets", "dfr-manager.ico"),  # NEW-32: Omega + DFR MANAGER icon (16-256 px)
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
