"""Build an offline update package (.dfrupdate) for Settings > About > Install update from file (NEW-30).

  python tools/build_update.py source            -> dist/DFR-Manager-<version>-source.dfrupdate (program files from git HEAD)
  python tools/build_update.py exe PATH\\TO.exe   -> dist/DFR-Manager-<version>-exe.dfrupdate

NEW-33: the package id is "DFR Manager" (PACKAGE_ID in server.py); packages with the old "DFR Manager Beta" id are refused. Only program files go in; data/, tests/ and anything outside the program folder are refused by design.
"""
import re
import subprocess
import zipfile
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
import upgrade_safety as upgrade  # noqa: E402

SERVER = (APP / "server.py").read_text(encoding="utf-8")
VERSION = re.search(r'APP_VERSION = "([\d.]+)"', SERVER).group(1)
PACKAGE_ID = re.search(r'PACKAGE_ID = "([^"]+)"', SERVER).group(1)
NAME = re.search(r'APP_NAME = "([^"]+)"', SERVER).group(1)
SKIP = ("tests/", "tools/", ".gitignore")


def main():
    kind = sys.argv[1] if len(sys.argv) > 1 else "source"
    out = APP / "dist"
    out.mkdir(exist_ok=True)
    if kind == "exe":
        exe = Path(sys.argv[2])
        files = {f"{NAME}.exe": exe}
    else:
        tracked = subprocess.run(["git", "ls-files"], cwd=APP, capture_output=True, text=True, check=True).stdout.splitlines()
        files = {rel: APP / rel for rel in tracked if not rel.startswith(SKIP)}
    # NEW-36: the exe package is LZMA-compressed (about a quarter smaller, so it fits a 25 MB e-mail attachment);
    # every released exe can read it. The source package stays deflated.
    compression = zipfile.ZIP_LZMA if kind == "exe" else zipfile.ZIP_DEFLATED
    target = upgrade.build_update(files, PACKAGE_ID, VERSION, kind, out / f"{NAME.replace(' ', '-')}-{VERSION}-{kind}.dfrupdate", display_name=NAME,
                                  compression=compression)
    print(target)


if __name__ == "__main__":
    main()
