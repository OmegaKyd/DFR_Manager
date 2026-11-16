"""Upgrade safety shared by DFR Manager (formerly DFR Manager Beta) and the DFR Supervisor Hub (NEW-30 / NEW-31 / NEW-32 / NEW-33).

- resolve_data_dir(): user data lives outside the program folder, in a per-user writable folder
  (%LOCALAPPDATA%\\<app name> on Windows). Overrides: DFR_DATA_DIR, or portable.txt beside the program.
  The first run finds a legacy <program>\\data folder, copies it (database via the SQLite backup API, so changes
  still in the -wal come along), verifies the copy, and leaves the old folder unchanged with a MOVED-TO.txt note.
- migrate(): a schema_version table and ordered, idempotent migrations. Before any pending migration it checks the
  database, writes a timestamped backup and verifies it. Each step runs in its own transaction (rolled back on an
  error); afterwards integrity, foreign keys and the row counts of protected tables are checked, and any failure
  restores the backup. A database from a newer program (higher schema) is refused and left untouched.
- Update packages (.dfrupdate): a zip with manifest.json (app, version, kind, min_from_version, SHA-256 per file)
  holding program files only. install_update() refuses downgrades, damaged files, data paths and anything outside
  the program folder, keeps the replaced files in .previous-version, and never touches the data folder.
- Renamed products (NEW-32): previous_names lists the earlier per-user folder names. A folder under an earlier name
  that already holds the database keeps being used, unchanged (nothing is moved, so a rollback to the old program
  still finds the same data). extra_legacy lists more old <program>\\data folders to adopt from (for example the
  sibling "DFR Manager Beta\\data" when the renamed program was unpacked into a new folder). read_update accepts any
  of several package ids (old and new names).
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import zipfile
from pathlib import Path


class NewerDatabase(RuntimeError):
    pass


class MigrationFailed(RuntimeError):
    pass


# ------------------------------------------------------------------ data folder
def per_user_base(env=None) -> Path:
    env = os.environ if env is None else env
    if env.get("LOCALAPPDATA"):
        return Path(env["LOCALAPPDATA"])
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(env.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def data_dir_choice(app_name: str, program_dir: Path, env=None, previous_names=(), db_name: str = "") -> tuple[Path, str]:
    """Where data goes, without changing anything on disk."""
    env = os.environ if env is None else env
    if env.get("DFR_DATA_DIR"):
        return Path(env["DFR_DATA_DIR"]).expanduser(), "override"
    if (program_dir / "portable.txt").exists():
        return program_dir / "data", "portable"
    base = per_user_base(env)
    if db_name and not (base / app_name / db_name).exists():
        for old in previous_names:  # NEW-32: keep using the folder under the earlier name; never split the data
            if (base / old / db_name).exists():
                return base / old, "per-user"
    return base / app_name, "per-user"


def resolve_data_dir(app_name: str, program_dir: Path, db_name: str, env=None, previous_names=(), extra_legacy=()) -> tuple[Path, str]:
    """Pick the data folder; on the first run of the per-user layout adopt the legacy <program>/data folder."""
    target, kind = data_dir_choice(app_name, program_dir, env, previous_names, db_name)
    if kind == "per-user" and not (target / db_name).exists():
        for legacy in [program_dir / "data", *[Path(p) for p in extra_legacy]]:
            if (legacy / db_name).exists() and has_user_data(legacy / db_name):
                adopt_legacy(legacy, target, db_name)
                kind = f"adopted from {legacy}"
                break
    target.mkdir(parents=True, exist_ok=True)
    return target, kind


def has_user_data(db: Path) -> bool:
    try:
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            return any(conn.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone() for t in tables if not t.startswith("sqlite_"))
        finally:
            conn.close()
    except sqlite3.Error:
        return True  # unreadable: copy it rather than ignore it


def table_counts(conn) -> dict:
    names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t: conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in names}


def adopt_legacy(legacy: Path, target: Path, db_name: str):
    stage = target.with_name(target.name + ".adopting")
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    try:
        for item in legacy.iterdir():
            if item.name.startswith(db_name) or item.name in ("server.pid", "hub.pid", "MOVED-TO.txt"):
                continue
            if item.is_dir():
                shutil.copytree(item, stage / item.name)
            else:
                shutil.copy2(item, stage / item.name)
        src = sqlite3.connect(f"file:{(legacy / db_name).as_posix()}?mode=ro", uri=True)
        dst = sqlite3.connect(stage / db_name)
        try:
            src.backup(dst)
            before, after = table_counts(src), table_counts(dst)
            healthy = dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            src.close()
            dst.close()
        if not healthy or before != after:
            raise MigrationFailed(f"The copy of {legacy} did not verify; nothing was changed.")
        (stage / "ADOPTED-FROM.txt").write_text(
            f"Copied from {legacy} on {dt.datetime.now():%Y-%m-%d %H:%M:%S}. The original folder was left unchanged.\n", encoding="utf-8")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            # The launcher may already have created the folder for its start.log: move the verified copy in item by item
            # (the database last, so a half-finished move is never mistaken for adopted data).
            for item in sorted(stage.iterdir(), key=lambda p: p.name.startswith(db_name)):
                if (target / item.name).exists():
                    keep = target / f"{item.name}.before-adopt"
                    shutil.rmtree(keep, ignore_errors=True) if keep.is_dir() else keep.unlink(missing_ok=True)
                    os.replace(target / item.name, keep)
                os.replace(item, target / item.name)
            stage.rmdir()
        else:
            os.replace(stage, target)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    try:
        (legacy / "MOVED-TO.txt").write_text(
            f"This program now keeps its data in:\n{target}\n\nThis folder is the old copy from before the move and is no longer used.\n"
            "It was left unchanged on purpose. Keep it as a spare copy.\n", encoding="utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------ migrations
def columns(conn, table) -> set:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def add_column(conn, table, column, definition):
    if column not in columns(conn, table):
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {column} {definition}')


def ensure_version_table(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL, app_version TEXT NOT NULL)")


def current_version(conn) -> int:
    try:
        return conn.execute("SELECT coalesce(max(version), 0) FROM schema_version").fetchone()[0]
    except sqlite3.OperationalError:
        return 0


def file_schema_version(path: Path) -> int:
    conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        return current_version(conn)
    finally:
        conn.close()


def latest_version(migrations) -> int:
    return migrations[-1][0] if migrations else 0


def migrate(db_path: Path, migrations: list, app_version: str, backups: Path, protected=(), keep=10, row_factory=None) -> dict:
    """migrations: [(number, name, fn(conn))], ordered. protected: tables whose rows a migration must never lose."""
    numbers = [m[0] for m in migrations]
    if numbers != sorted(set(numbers)):
        raise ValueError("Migration numbers must be unique and in order.")
    latest = latest_version(migrations)
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    existed = db_path.exists() and db_path.stat().st_size > 0
    conn = sqlite3.connect(db_path, isolation_level=None, timeout=30)
    if row_factory:
        conn.row_factory = row_factory
    report = {"from": 0, "to": latest, "applied": [], "backup": None}
    try:
        current = current_version(conn)
        report["from"] = current
        if current > latest:
            raise NewerDatabase(f"This data was last used by a newer version of the program (data schema {current}; this version understands up to {latest}). "
                                "Install the newer version again. Nothing was changed.")
        pending = [m for m in migrations if m[0] > current]
        if not pending:
            return report
        backup = None
        before = {}
        if existed:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise MigrationFailed("The database failed its integrity check before the upgrade. Nothing was changed; restore a backup.")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            backups.mkdir(parents=True, exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = backups / f"{db_path.stem}-schema{current}-before-{app_version}-{stamp}.db"
            n = 1
            while backup.exists():
                n += 1
                backup = backups / f"{db_path.stem}-schema{current}-before-{app_version}-{stamp}-{n}.db"
            dst = sqlite3.connect(backup)
            try:
                conn.backup(dst)
                verified = dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            finally:
                dst.close()
            if not verified:
                raise MigrationFailed("The automatic pre-upgrade backup did not verify. Nothing was changed.")
            report["backup"] = str(backup)
            before = table_counts(conn)
        try:
            ensure_version_table(conn)
            for number, name, fn in pending:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    fn(conn)
                    conn.execute("INSERT INTO schema_version VALUES (?,?,?,?)", (number, name, dt.datetime.now().isoformat(timespec="seconds"), app_version))
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
                report["applied"].append(number)
            after = table_counts(conn)
            lost = {t: (before[t], after.get(t, 0)) for t in protected if t in before and after.get(t, 0) < before[t]}
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or conn.execute("PRAGMA foreign_key_check").fetchall() or lost:
                raise MigrationFailed(f"the check after the upgrade failed (rows lost: {lost or 'none'})")
        except Exception as exc:
            conn.close()
            conn = None
            if backup:
                restore_file(backup, db_path)
                raise MigrationFailed(f"The upgrade stopped at a failing step and the data was put back from the automatic backup {backup.name}. "
                                      f"Nothing was lost. Details: {exc}") from exc
            raise MigrationFailed(f"Creating the database failed: {exc}") from exc
        if backups.exists():
            for old in sorted(backups.glob(f"{db_path.stem}-schema*-before-*.db"))[:-keep]:
                old.unlink(missing_ok=True)
        return report
    finally:
        if conn is not None:
            conn.close()


def restore_file(backup: Path, db_path: Path):
    for side in (db_path.with_name(db_path.name + "-wal"), db_path.with_name(db_path.name + "-shm")):
        side.unlink(missing_ok=True)
    tmp = db_path.with_name(db_path.name + ".restoring")
    shutil.copy2(backup, tmp)
    os.replace(tmp, db_path)


# ------------------------------------------------------------------ update packages
DATA_PREFIXES = ("data/", "vault/", "portable.txt", ".previous-version/", ".update-staging/")


def vtuple(version: str) -> tuple:
    return tuple(int(part) for part in str(version).split("."))


def build_update(files: dict, app: str, version: str, kind: str, out: Path, min_from: str = "0.0.0", display_name: str = "",
                 compression: int = zipfile.ZIP_DEFLATED) -> Path:
    """files: {relative posix path: source Path}. kind: 'source' (program folder) or 'exe' (a single exe).
    NEW-36: compression=zipfile.ZIP_LZMA makes the exe package much smaller; every released exe (1.30.x, 1.0.0) bundles
    _lzma, and read_update uses zipfile, so they all read it."""
    entries = []
    with zipfile.ZipFile(out, "w", compression) as archive:
        for rel, src in sorted(files.items()):
            check_program_path(rel)
            raw = Path(src).read_bytes()
            archive.writestr("program/" + rel, raw)
            entries.append({"path": rel, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)})
        archive.writestr("manifest.json", json.dumps({"app": app, **({"display_name": display_name} if display_name else {}), "version": version, "kind": kind, "min_from_version": min_from,
                                                      "built": dt.datetime.now().isoformat(timespec="seconds"), "files": entries}, indent=1))
    return out


def check_program_path(rel: str):
    parts = Path(rel).parts
    if not rel or rel.startswith(("/", "\\")) or ":" in rel or ".." in parts or rel.replace("\\", "/").startswith(DATA_PREFIXES) or "__pycache__" in parts:
        raise ValueError(f"The update package was refused: it contains {rel!r}, which is not a program file. Nothing was changed.")


def read_update(package: Path, app, installed_version: str) -> tuple[dict, dict]:
    """Verify a package completely before anything is changed. Returns (manifest, {rel: bytes}).
    app: the package id, or a tuple of accepted ids (the first is the name used in messages)."""
    ids = (app,) if isinstance(app, str) else tuple(app)
    try:
        archive = zipfile.ZipFile(package)
    except zipfile.BadZipFile:
        raise ValueError("That file is not an update package (.dfrupdate).") from None
    with archive:
        try:
            manifest = json.loads(archive.read("manifest.json"))
        except (KeyError, ValueError):
            raise ValueError("That file is not an update package: it has no readable manifest.") from None
        if manifest.get("app") not in ids:
            shown = manifest.get("display_name")
            if shown and shown != manifest.get("app"):  # e.g. a pre-release package with the same display name but another id
                raise ValueError(f"That update is a {shown!r} package with the id {manifest.get('app')!r}, which this program does not accept "
                                 f"(it takes {ids[0]!r} packages). Nothing was changed.")
            raise ValueError(f"That update is for {manifest.get('app')!r}, not {ids[0]}. Nothing was changed.")
        if vtuple(manifest["version"]) <= vtuple(installed_version):
            raise ValueError(f"That update is version {manifest['version']}; version {installed_version} is already installed. Nothing was changed.")
        if vtuple(installed_version) < vtuple(manifest.get("min_from_version") or "0.0.0"):
            raise ValueError(f"Install version {manifest['min_from_version']} first, then this update.")
        files = {}
        for entry in manifest.get("files") or []:
            rel = entry["path"]
            check_program_path(rel)
            try:
                raw = archive.read("program/" + rel)
            except KeyError:
                raise ValueError(f"The update package is incomplete ({rel} is missing). Nothing was changed.") from None
            if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise ValueError(f"The update package is damaged ({rel} does not match its checksum). Nothing was changed.")
            files[rel] = raw
        if not files:
            raise ValueError("The update package has no files.")
    return manifest, files


def install_files(program_dir: Path, files: dict) -> Path:
    """Replace program files only; keep the replaced ones in .previous-version (one-step program rollback)."""
    stage = program_dir / ".update-staging"
    prev = program_dir / ".previous-version"
    shutil.rmtree(stage, ignore_errors=True)
    for rel, raw in files.items():
        dest = stage / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
    shutil.rmtree(prev, ignore_errors=True)
    prev.mkdir(parents=True)
    for rel in files:
        current = program_dir / rel
        if current.exists():
            (prev / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(current, prev / rel)
        current.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage / rel, current)
    shutil.rmtree(stage, ignore_errors=True)
    return prev


def child_env(env=None) -> dict:
    """Environment for a program started from a one-file exe (the update .bat, and through it the new exe).
    PyInstaller passes its own _PYI_* / _MEIPASS2 variables down; a new exe that inherits them treats itself as the
    old exe's child and looks for the old, already deleted _MEI folder ("Failed to load Python DLL")."""
    env = dict(os.environ if env is None else env)
    for key in list(env):
        if key.upper().startswith("_PYI") or key.upper() == "_MEIPASS2":
            del env[key]
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def exe_swap_script(exe: Path, new_exe: Path, pid: int, args: str = "", parent_pid: int = 0) -> str:
    """Windows batch run after the program quits: waits for the process (and the one-file exe's launcher process,
    which holds the exe open a moment longer) to end, swaps the exe, and starts it again with the same options
    (e.g. --port). If the exe stays locked, the old version is started again and update-failed.txt says why."""
    old = exe.with_suffix(".previous.exe")
    run = f"start \"\" \"{exe}\"{' ' + args if args else ''}\r\n"
    sleep = "(timeout /t 1 /nobreak >nul 2>&1 || ping -n 2 127.0.0.1 >nul)"
    # each wait gives up after ~60 s (the move below then retries), so an unexpected parent process can never hang it
    waits = "".join(f"set w=0\r\n:wait{n}\r\nset /a w+=1\r\nif %w% gtr 60 goto waited{n}\r\n"
                    f"tasklist /FI \"PID eq {p}\" 2>nul | find \" {p} \" >nul && ({sleep} & goto wait{n})\r\n:waited{n}\r\n"
                    for n, p in enumerate(x for x in (pid, parent_pid) if x))
    return (
        "@echo off\r\nset tries=0\r\n" + waits +
        f"copy /y \"{exe}\" \"{old}\" >nul\r\n"
        f":swap\r\nmove /y \"{new_exe}\" \"{exe}\" >nul 2>&1 && goto started\r\n"
        f"set /a tries+=1\r\nif %tries% lss 60 ({sleep} & goto swap)\r\n"
        "echo The update could not replace the program because it stayed in use. The old version was started again; "
        "your data was not touched. Try Install update from file again.> \"%~dp0update-failed.txt\"\r\n"
        + run + "del \"%~f0\"\r\nexit /b 1\r\n"
        ":started\r\n" + run + "del \"%~f0\"\r\n"
    )
