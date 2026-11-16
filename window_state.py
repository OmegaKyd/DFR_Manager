"""NEW-77 (1.0.15): remember the desk window's size, position and maximized state between launches.

The desk opens in its own Chrome/Edge app window (server.open_app_window: --app=URL with a profile under the data
folder). The page reports its outer bounds (window.screenX / screenY / outerWidth / outerHeight, in the browser's
screen coordinates) and whether it fills the screen's work area (maximized); they are kept in window-state.json in
this computer's data folder (not the vault: every computer has its own screens). The next launch - start.bat and the
exe both start through server.main - passes them back as --window-position / --window-size / --start-maximized.
A saved place that is not on any screen now (a monitor was unplugged, a resolution changed) falls back to the
default size, placed by the browser on the main screen."""
import json
import os
import sys
from pathlib import Path

FILE_NAME = "window-state.json"
DEFAULT_SIZE = (1440, 900)
MIN_SIZE = (640, 480)
MAX_SIDE = 16384
TITLE_STRIP = 40          # the window's top strip (its title bar) must be on a screen so it can be dragged
MIN_VISIBLE = 120         # ...at least this much of it


def _int(value, low=-MAX_SIDE, high=MAX_SIDE):
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        return None
    return number if low <= number <= high else None


def clean(payload) -> dict:
    """The page's report, checked. {} when it is not usable. Bounds are absent when only the maximized flag is known
    (the page opened maximized and has never been a normal window)."""
    if not isinstance(payload, dict):
        return {}
    out = {"maximized": bool(payload.get("maximized"))}
    x, y = _int(payload.get("x")), _int(payload.get("y"))
    width, height = _int(payload.get("width"), MIN_SIZE[0] // 2, MAX_SIDE), _int(payload.get("height"), MIN_SIZE[1] // 2, MAX_SIDE)
    if None not in (x, y, width, height):
        out.update(x=x, y=y, width=max(width, MIN_SIZE[0]), height=max(height, MIN_SIZE[1]))
    screen = payload.get("screen") if isinstance(payload.get("screen"), dict) else {}
    s = [_int(screen.get(k)) for k in ("left", "top", "width", "height")]
    if None not in s and s[2] > 0 and s[3] > 0:
        out["screen"] = {"left": s[0], "top": s[1], "width": s[2], "height": s[3]}
    return out if (len(out) > 1 or out["maximized"]) else {}


def path_in(folder) -> Path:
    return Path(folder) / FILE_NAME


def load(folder) -> dict:
    try:
        return clean(json.loads(path_in(folder).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def save(folder, payload) -> dict:
    """Keep the report. A maximized report without bounds keeps the last normal bounds, so un-maximizing after the
    next launch gives the size the examiner chose."""
    state = clean(payload)
    if not state:
        return {}
    old = load(folder)
    if "x" not in state:
        for key in ("x", "y", "width", "height"):
            if key in old:
                state[key] = old[key]
        if "screen" not in state and "screen" in old:
            state["screen"] = old["screen"]
    if state == old:
        return state
    target = path_in(folder)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(temp, target)
    return state


def monitors() -> list:
    """The work areas (left, top, right, bottom) of the screens attached now; [] when they cannot be read."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        found = []
        user32 = ctypes.windll.user32
        proc_type = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def callback(handle, _dc, _rect, _data):
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
                r = info.rcWork
                found.append((r.left, r.top, r.right, r.bottom))
            return 1

        user32.EnumDisplayMonitors(None, None, proc_type(callback), 0)
        return found
    except Exception:
        return []


def _overlap(a, b):
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    return (width, height) if width > 0 and height > 0 else (0, 0)


def placement(state: dict, screens: list) -> dict:
    """{'x','y','width','height','maximized'} to open with; x / y are None for 'let the browser place it'."""
    maximized = bool(state.get("maximized"))
    default = {"x": None, "y": None, "width": DEFAULT_SIZE[0], "height": DEFAULT_SIZE[1], "maximized": maximized}
    if "x" not in state:
        return default
    x, y, width, height = state["x"], state["y"], state["width"], state["height"]
    if not screens and state.get("screen"):
        # The screens cannot be read here (not Windows): the screen the page was on when it saved is used.
        s = state["screen"]
        screens = [(s["left"], s["top"], s["left"] + s["width"], s["top"] + s["height"])]
    if not screens:
        return default
    strip = (x, y, x + width, y + TITLE_STRIP)
    best = None
    for screen in screens:
        w, h = _overlap(strip, screen)
        if w >= min(MIN_VISIBLE, width) and h >= TITLE_STRIP // 2:
            best = screen
            break
    if best is None:
        return default
    # A window bigger than its screen now (a lower resolution) is made to fit it.
    width = min(width, best[2] - best[0]) if best[2] - best[0] >= MIN_SIZE[0] else width
    height = min(height, best[3] - best[1]) if best[3] - best[1] >= MIN_SIZE[1] else height
    return {"x": x, "y": y, "width": width, "height": height, "maximized": maximized}


def launch_args(folder, screens=None) -> list:
    """The Chrome/Edge window flags for the next app window."""
    spot = placement(load(folder), monitors() if screens is None else screens)
    args = [f"--window-size={spot['width']},{spot['height']}"]
    if spot["x"] is not None:
        args.append(f"--window-position={spot['x']},{spot['y']}")
    if spot["maximized"]:
        args.append("--start-maximized")
    return args
