"""NEW-38: the Windows Vista+ folder picker (the Explorer-style 'Select Folder' window, IFileOpenDialog with
FOS_PICKFOLDERS) called in-process through plain ctypes COM, so it works in the PyInstaller exe without PowerShell,
pywin32 or comtypes.

pick_folder(start, title) opens the dialog IN `start` (SetFolder + SetDefaultFolder, and `places` are pinned at the
top of the navigation pane), owned by a hidden top-most window so it opens on top of the app window (centred on it
when it can be found) and asks Windows for the foreground. Returns the chosen folder path, or "" when cancelled.
Raises PickerUnavailable when the dialog can't be created or shown (the caller then falls back to the older pickers).
Windows only; importing it elsewhere is harmless."""
from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import POINTER, byref, c_uint, c_ulong, c_void_p, c_wchar_p

HRESULT = ctypes.c_long
ERROR_CANCELLED = ctypes.c_long(0x800704C7).value  # HRESULT_FROM_WIN32(ERROR_CANCELLED)
FOS_NOCHANGEDIR, FOS_PICKFOLDERS, FOS_FORCEFILESYSTEM, FOS_PATHMUSTEXIST = 0x8, 0x20, 0x40, 0x800
SIGDN_FILESYSPATH = ctypes.c_int(0x80058000).value
FDAP_TOP = 1
CLSCTX_INPROC_SERVER = 1
COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE = 0x2, 0x4
CLSID_FILE_OPEN_DIALOG = "{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}"
IID_IFILE_OPEN_DIALOG = "{D57C7288-D4AD-4768-BE02-9D969532D960}"
IID_ISHELL_ITEM = "{43826D1E-E718-42EE-BC55-A1E261C37BFE}"

# vtable slots (IUnknown 0-2, IModalWindow 3, IFileDialog 4-26, IFileOpenDialog 27-28; IShellItem 3-7)
SHOW, SET_OPTIONS, GET_OPTIONS, SET_DEFAULT_FOLDER, SET_FOLDER, SET_TITLE, SET_OK_LABEL, GET_RESULT, ADD_PLACE = 3, 9, 10, 11, 12, 17, 18, 20, 21
RELEASE, ITEM_GET_DISPLAY_NAME = 2, 5

LAST_ERROR = ""  # what made the modern dialog unavailable the last time (for the desk log / tests)


class PickerUnavailable(RuntimeError):
    pass


_DLLS: dict = {}


def _dll(name: str):
    """Private WinDLL handles with full argtypes/restype (handles and pointers are 64-bit; nothing else in the app
    shares these function objects, so setting the prototypes here can't change other ctypes callers)."""
    if not _DLLS:
        from ctypes import wintypes as w
        user32, ole32, shell32, kernel32 = (ctypes.WinDLL(n) for n in ("user32", "ole32", "shell32", "kernel32"))
        protos = [
            (ole32.CoInitializeEx, [c_void_p, w.DWORD], HRESULT),
            (ole32.CoUninitialize, [], None),
            (ole32.CoCreateInstance, [POINTER(GUID), c_void_p, w.DWORD, POINTER(GUID), POINTER(c_void_p)], HRESULT),
            (ole32.CLSIDFromString, [c_wchar_p, POINTER(GUID)], HRESULT),
            (ole32.CoTaskMemFree, [c_void_p], None),
            (shell32.SHCreateItemFromParsingName, [c_wchar_p, c_void_p, POINTER(GUID), POINTER(c_void_p)], HRESULT),
            (user32.EnumWindows, [c_void_p, c_void_p], w.BOOL),
            (user32.IsWindowVisible, [c_void_p], w.BOOL),
            (user32.GetWindowTextLengthW, [c_void_p], ctypes.c_int),
            (user32.GetWindowTextW, [c_void_p, c_wchar_p, ctypes.c_int], ctypes.c_int),
            (user32.GetWindowRect, [c_void_p, POINTER(RECT)], w.BOOL),
            (user32.GetSystemMetrics, [ctypes.c_int], ctypes.c_int),
            (user32.CreateWindowExW, [w.DWORD, c_wchar_p, c_wchar_p, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      c_void_p, c_void_p, c_void_p, c_void_p], c_void_p),
            (user32.ShowWindow, [c_void_p, ctypes.c_int], w.BOOL),
            (user32.DestroyWindow, [c_void_p], w.BOOL),
            (user32.GetForegroundWindow, [], c_void_p),
            (user32.GetWindowThreadProcessId, [c_void_p, c_void_p], w.DWORD),
            (user32.AttachThreadInput, [w.DWORD, w.DWORD, w.BOOL], w.BOOL),
            (user32.SetWindowPos, [c_void_p, c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint], w.BOOL),
            (user32.SetForegroundWindow, [c_void_p], w.BOOL),
            (user32.BringWindowToTop, [c_void_p], w.BOOL),
            (kernel32.GetCurrentThreadId, [], w.DWORD),
        ]
        for fn, argtypes, restype in protos:
            fn.argtypes, fn.restype = argtypes, restype
        _DLLS.update(user32=user32, ole32=ole32, shell32=shell32, kernel32=kernel32)
    return _DLLS[name]


def _create_dialog(dialog: c_void_p) -> int:
    """CoCreateInstance(CLSID_FileOpenDialog) into `dialog`; returns the HRESULT (tests swap this for a fake object)."""
    clsid, iid = _guid(CLSID_FILE_OPEN_DIALOG), _guid(IID_IFILE_OPEN_DIALOG)
    return _dll("ole32").CoCreateInstance(byref(clsid), None, CLSCTX_INPROC_SERVER, byref(iid), byref(dialog))


class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _guid(text: str) -> GUID:
    guid = GUID()
    hr = _dll("ole32").CLSIDFromString(text, byref(guid))
    if hr != 0:
        raise PickerUnavailable(f"CLSIDFromString {text} failed (0x{hr & 0xFFFFFFFF:08X})")
    return guid


def _method(obj: c_void_p, slot: int, *argtypes):
    """The COM method in vtable `slot` of the interface pointer `obj`, bound to it (stdcall, returns HRESULT)."""
    vtable = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(HRESULT, c_void_p, *argtypes)
    fn = proto(vtable[slot])
    return lambda *args: fn(obj, *args)


def _check(hr: int, what: str) -> None:
    if hr < 0:
        raise PickerUnavailable(f"{what} failed (0x{hr & 0xFFFFFFFF:08X})")


def _shell_item(path: str) -> c_void_p:
    item = c_void_p()
    shell32 = _dll("shell32")
    iid = _guid(IID_ISHELL_ITEM)
    _check(shell32.SHCreateItemFromParsingName(path, None, byref(iid), byref(item)), f"opening the folder {path}")
    return item


def _release(obj: c_void_p) -> None:
    if obj:
        try:
            ctypes.WINFUNCTYPE(c_ulong, c_void_p)(ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents[RELEASE])(obj)
        except Exception:
            pass


def _app_window_rect():
    """The DFR Manager app window (its title starts with 'DFR Manager'), so the dialog can be centred on it."""
    user32 = _dll("user32")
    found = []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, c_void_p, c_void_p)

    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value.startswith("DFR Manager"):
                    rect = RECT()
                    if user32.GetWindowRect(hwnd, byref(rect)) and rect.right - rect.left > 200:
                        found.append(rect)
                        return False
        return True

    callback = enum_proc(visit)
    user32.EnumWindows(ctypes.cast(callback, c_void_p), None)
    return found[0] if found else None


def _owner_window() -> c_void_p:
    """A hidden top-most tool window that owns the dialog: an owned window stays above its top-most owner, so the
    picker opens on top of the browser / app window even though the desk itself has no visible window."""
    user32 = _dll("user32")
    try:
        rect = _app_window_rect()
    except Exception:  # noqa: BLE001 - centring is cosmetic
        rect = None
    if rect is not None:
        x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 3
    else:
        x, y = user32.GetSystemMetrics(0) // 2, user32.GetSystemMetrics(1) // 3
    WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_POPUP = 0x8, 0x80, 0x80000000
    hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW, "STATIC", "DFR Manager", WS_POPUP, x - 300, y, 1, 1, None, None, None, None)
    if hwnd:
        user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE (1x1 px, effectively invisible)
        _bring_forward(hwnd)
    return c_void_p(hwnd or 0)


def _bring_forward(hwnd) -> None:
    """Ask for the foreground (Windows only grants it to the process the user is using, so borrow that thread's input)."""
    user32, kernel32 = _dll("user32"), _dll("kernel32")
    try:
        fg = user32.GetForegroundWindow()
        fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        me = kernel32.GetCurrentThreadId()
        attached = bool(fg_thread and fg_thread != me and user32.AttachThreadInput(me, fg_thread, True))
        user32.SetWindowPos(hwnd, c_void_p(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)  # HWND_TOPMOST, NOSIZE|NOMOVE|NOACTIVATE
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
        if attached:
            user32.AttachThreadInput(me, fg_thread, False)
    except Exception:
        pass


def _run(start: str, title: str, places: list[str], ok_label: str, result: dict) -> None:
    try:
        ole32, user32 = _dll("ole32"), _dll("user32")
    except Exception as exc:  # noqa: BLE001
        result["error"] = PickerUnavailable(f"loading the Windows DLLs failed: {exc}")
        return
    hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE)
    initialized = hr >= 0
    dialog, folder, chosen, owner = c_void_p(), c_void_p(), c_void_p(), c_void_p()
    extra: list[c_void_p] = []
    try:
        _check(_create_dialog(dialog), "CoCreateInstance(FileOpenDialog)")
        if not dialog:
            raise PickerUnavailable("CoCreateInstance(FileOpenDialog) returned no object")
        options = c_uint()
        _check(_method(dialog, GET_OPTIONS, POINTER(c_uint))(byref(options)), "GetOptions")
        _check(_method(dialog, SET_OPTIONS, c_uint)(options.value | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR), "SetOptions")
        if title:
            _method(dialog, SET_TITLE, c_wchar_p)(title)
        if ok_label:
            _method(dialog, SET_OK_LABEL, c_wchar_p)(ok_label)
        if start:
            folder = _shell_item(start)
            _check(_method(dialog, SET_DEFAULT_FOLDER, c_void_p)(folder), "SetDefaultFolder")
            _check(_method(dialog, SET_FOLDER, c_void_p)(folder), "SetFolder")  # always open here, not the last-used folder
        for place in places:
            try:
                item = _shell_item(place)
                extra.append(item)
                _method(dialog, ADD_PLACE, c_void_p, ctypes.c_int)(item, FDAP_TOP)
            except PickerUnavailable:
                pass
        owner = _owner_window()
        result["shown"] = True
        hr = _method(dialog, SHOW, c_void_p)(owner)
        if hr == ERROR_CANCELLED:
            result["path"] = ""
            return
        _check(hr, "Show")
        _check(_method(dialog, GET_RESULT, POINTER(c_void_p))(byref(chosen)), "GetResult")
        name = c_void_p()
        _check(_method(chosen, ITEM_GET_DISPLAY_NAME, ctypes.c_int, POINTER(c_void_p))(SIGDN_FILESYSPATH, byref(name)), "GetDisplayName")
        try:
            result["path"] = ctypes.wstring_at(name.value)
        finally:
            ole32.CoTaskMemFree(name.value)
    except Exception as exc:  # noqa: BLE001 - every failure means "use the fallback picker"
        if not isinstance(exc, PickerUnavailable):
            import traceback
            where = traceback.extract_tb(exc.__traceback__)[-1]
            exc = PickerUnavailable(f"{exc.__class__.__name__}: {exc} (at {where.name}:{where.lineno})")
        result["error"] = exc
    finally:
        for obj in [chosen, folder, *extra, dialog]:
            _release(obj)
        if owner:
            try:
                user32.DestroyWindow(owner)
            except Exception:  # noqa: BLE001
                pass
        if initialized:
            ole32.CoUninitialize()


def pick_folder(start: str = "", title: str = "", places: list[str] | None = None, ok_label: str = "Select folder") -> str:
    global LAST_ERROR
    if sys.platform != "win32":
        raise PickerUnavailable("not Windows")
    result: dict = {}
    # its own thread: the dialog needs a single-threaded COM apartment, whatever the request thread was set up as
    worker = threading.Thread(target=_run, args=(start, title, list(places or []), ok_label, result), name="dfr-folder-picker", daemon=True)
    worker.start()
    worker.join()
    if "error" in result:
        LAST_ERROR = str(result["error"])
        raise result["error"]
    LAST_ERROR = ""
    return result.get("path", "")
