"""Check that the Python packages the desk needs are installed; install any that are missing.

Run by start.bat, start-console.bat, start-hidden.vbs and start.sh before the desk starts.
It uses the same Python that runs it (sys.executable), so pip installs into the right place.
Results are appended to start.log in the data folder (%LOCALAPPDATA%\\DFR Manager).

Exit code 0: the desk can start (an optional package may still be missing; a note is printed).
Exit code 1: a required package is missing and could not be installed.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from upgrade_safety import data_dir_choice  # standard library only

LOG = data_dir_choice("DFR Manager", HERE)[0] / "start.log"  # NEW-30: logs live with the data, not the program
# import name -> pip name
REQUIRED = {"docx": "python-docx", "openpyxl": "openpyxl", "pypdf": "pypdf"}
OPTIONAL = {"reportlab": "reportlab"}  # chain of custody PDF printing
OPTIONAL_USE = {"reportlab": "Chain of custody PDF printing"}


def log(message: str) -> None:
    print(message)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}\n")
    except OSError:
        pass


def missing(names) -> list[str]:
    """Import each package in a fresh Python, so a package installed just now is seen."""
    gone = []
    for name in names:
        result = subprocess.run([sys.executable, "-c", f"import {name}"], capture_output=True, text=True)
        if result.returncode != 0:
            gone.append(name)
    return gone


def pip_install(extra: list[str]) -> bool:
    command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--retries", "1",
               "--timeout", "20", *extra, "-r", str(HERE / "requirements.txt")]
    log("Running: " + " ".join(command))
    result = subprocess.run(command, capture_output=True, text=True)
    try:
        with LOG.open("a", encoding="utf-8") as handle:
            handle.write(result.stdout[-6000:] + result.stderr[-6000:])
    except OSError:
        pass
    log(f"pip finished with exit code {result.returncode}")
    if "No module named pip" in result.stderr:
        log(f'pip is not installed for this Python. Add it with: "{sys.executable}" -m ensurepip --upgrade')
    return result.returncode == 0


def main() -> int:
    wanted = {**REQUIRED, **OPTIONAL}
    gone = missing(wanted)
    log(f"Python {sys.version.split()[0]} at {sys.executable}")
    if not gone:
        log("Python packages: all installed.")
        return 0
    log("Missing Python packages: " + ", ".join(wanted[name] for name in gone))
    log("Installing them now (this needs the internet and can take a minute)...")
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    if not pip_install([]) and not in_venv:
        log("Trying again with --user (installs for this user account only)...")
        pip_install(["--user"])
    gone = missing(wanted)
    required_gone = [name for name in gone if name in REQUIRED]
    if required_gone:
        names = ", ".join(REQUIRED[name] for name in required_gone)
        log("")
        log(f"The desk cannot start: {names} could not be installed.")
        log("If this computer is offline, connect it to the internet and start the desk again.")
        log("Or install the packages yourself. From the program folder run:")
        log(f'    "{sys.executable}" -m pip install -r requirements.txt')
        log("The pip output is in data\\start.log." if os.name == "nt" else "The pip output is in data/start.log.")
        return 1
    for name in gone:
        log("")
        log(f"Note: {OPTIONAL_USE[name]} is off because {OPTIONAL[name]} could not be installed. The desk will start anyway.")
        log(f'To turn it on later, run from the program folder: "{sys.executable}" -m pip install -r requirements.txt')
    if not gone:
        log("Python packages: installed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
