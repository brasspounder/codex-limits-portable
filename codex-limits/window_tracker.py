# -*- coding: utf-8 -*-
"""
Win32 helpers for attaching the floating Codex Limits badge to OpenAI.Codex (ChatGPT.exe):
- Fast Toolhelp32 process enumeration (no PowerShell polling overhead)
- DWM extended frame bounds for crisp positioning on Windows 11
- Per-monitor DPI scaling
- Visibility & occlusion check (hides when Codex is minimized, hidden, or covered)
- Windows 11 rounded corners & Acrylic backdrop helper
- Single-instance mutex
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import time

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_ALREADY_EXISTS = 183

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWCP_ROUND = 2
DWMSBT_TRANSIENTWINDOW = 3  # Acrylic

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008

HWND_TOPMOST = wt.HWND(-1)
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

GW_HWNDPREV = 3
GA_ROOT = 2

PROCESS_TERMINATE = 0x0001
MAX_PATH = 260

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", ctypes.c_wchar * MAX_PATH),
    ]


kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE

kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wt.BOOL

kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wt.BOOL

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE

kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL

kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL

kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE

kernel32.GetLastError.argtypes = []
kernel32.GetLastError.restype = wt.DWORD

kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
kernel32.TerminateProcess.restype = wt.BOOL

user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL

user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL

user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL

user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL

user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int

user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wt.HWND

user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL

user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND

user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND

user32.GetDpiForWindow.argtypes = [wt.HWND]
user32.GetDpiForWindow.restype = wt.UINT

user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int

user32.WindowFromPoint.argtypes = [wt.POINT]
user32.WindowFromPoint.restype = wt.HWND

user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL

LONG_PTR = ctypes.c_ssize_t
if hasattr(user32, "GetWindowLongPtrW"):
    _GetWindowLongPtrW = user32.GetWindowLongPtrW
    _GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    _GetWindowLongPtrW.restype = LONG_PTR
    _SetWindowLongPtrW = user32.SetWindowLongPtrW
    _SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, LONG_PTR]
    _SetWindowLongPtrW.restype = LONG_PTR
else:
    _GetWindowLongPtrW = user32.GetWindowLongW
    _GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    _GetWindowLongPtrW.restype = ctypes.c_long
    _SetWindowLongPtrW = user32.SetWindowLongW
    _SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
    _SetWindowLongPtrW.restype = ctypes.c_long

dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
dwmapi.DwmGetWindowAttribute.restype = ctypes.HRESULT

dwmapi.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
dwmapi.DwmSetWindowAttribute.restype = ctypes.HRESULT

EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [EnumWindowsProc, wt.LPARAM]
user32.EnumWindows.restype = wt.BOOL


_CODEX_HELPER_EXES = frozenset({
    "chatgpt.exe",
    "codex.exe",
    "codex-code-mode-host.exe",
    "codex-command-runner.exe",
    "codex-windows-sandbox-setup.exe",
    "rg.exe",
    "node.exe",
    "node_repl.exe",
})


ERROR_NO_MORE_FILES = 18


def _is_trusted_codex_path(path: str, desktop_only: bool = False) -> bool:
    low = (path or "").lower()
    base = os.path.basename(low)
    if "\\windowsapps\\openai.codex_" in low:
        return (low.endswith("\\app\\chatgpt.exe") if desktop_only else base in _CODEX_HELPER_EXES)
    if not desktop_only and "\\appdata\\local\\openai\\codex\\" in low:
        return base in _CODEX_HELPER_EXES
    return False


def _query_handle_image_path(handle: wt.HANDLE) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    size = wt.DWORD(len(buf))
    if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
        return buf.value
    return ""


def _query_image_path(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        return _query_handle_image_path(handle)
    finally:
        kernel32.CloseHandle(handle)


def get_codex_desktop_pids() -> set[int] | None:
    """Return PIDs of ChatGPT.exe belonging to OpenAI.Codex MSIX, or None on discovery error."""
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return None
    pids: set[int] = set()
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            return None
        while True:
            if pe.szExeFile.lower() == "chatgpt.exe":
                if _is_trusted_codex_path(_query_image_path(pe.th32ProcessID), desktop_only=True):
                    pids.add(int(pe.th32ProcessID))
            if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                err = kernel32.GetLastError()
                if err not in (0, ERROR_NO_MORE_FILES):
                    return None
                break
    finally:
        kernel32.CloseHandle(snap)
    return pids


def get_codex_related_pids() -> set[int] | None:
    """Return PIDs of OpenAI.Codex desktop/helper processes, or None on snapshot error."""
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return None
    self_pid = os.getpid()
    pids: set[int] = set()
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            return None
        while True:
            pid = int(pe.th32ProcessID)
            if pid != self_pid:
                if _is_trusted_codex_path(_query_image_path(pid), desktop_only=False):
                    pids.add(pid)
            if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                err = kernel32.GetLastError()
                if err not in (0, ERROR_NO_MORE_FILES):
                    return None
                break
    finally:
        kernel32.CloseHandle(snap)
    return pids


def terminate_codex_desktop_processes(timeout_sec: float = 5.0) -> bool:
    """
    Terminate OpenAI.Codex processes safely.
    - Returns False (fail-closed) if process discovery fails (None).
    - Re-validates image path on the SAME OpenProcess handle before terminating (no PID-reuse kill).
    """
    deadline = time.monotonic() + max(1.0, timeout_sec)
    while time.monotonic() < deadline:
        pids = get_codex_related_pids()
        if pids is None:
            return False
        if not pids:
            return True
        for pid in pids:
            h = kernel32.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if h:
                try:
                    if _is_trusted_codex_path(_query_handle_image_path(h), desktop_only=False):
                        kernel32.TerminateProcess(h, 0)
                finally:
                    kernel32.CloseHandle(h)
        time.sleep(0.25)
    remaining = get_codex_related_pids()
    return remaining is not None and not bool(remaining)


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not hwnd or not user32.IsWindow(hwnd):
        return None
    r = wt.RECT()
    hr = dwmapi.DwmGetWindowAttribute(
        hwnd,
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(r),
        ctypes.sizeof(r),
    )
    if hr != 0:
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
    return (int(r.left), int(r.top), int(r.right), int(r.bottom))


def _is_rects_overlapping(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _get_class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, len(buf))
    return buf.value


def is_window_cloaked(hwnd: int) -> bool:
    """True for DWM-cloaked windows (e.g. hidden UWP/Start/other virtual desktop windows)."""
    if not hwnd:
        return False
    cloaked = wt.DWORD(0)
    hr = dwmapi.DwmGetWindowAttribute(
        hwnd,
        DWMWA_CLOAKED,
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    return hr == 0 and bool(cloaked.value)


def is_region_occluded(
    target_hwnd: int,
    badge_rect: tuple[int, int, int, int],
    own_hwnds: set[int],
    target_pids: set[int] | None = None,
) -> bool:
    """
    True if another visible, non-cloaked, non-overlay top-level window overlaps the
    badge region (physical pixels) above the Codex window in Z-order — including
    always-on-top windows even when Codex is foreground.
    """
    if not target_hwnd or not user32.IsWindow(target_hwnd):
        return True

    cur = user32.GetWindow(target_hwnd, GW_HWNDPREV)
    steps = 0
    while cur and steps < 120:
        steps += 1
        cur_int = int(cur)
        if cur_int not in own_hwnds and user32.IsWindowVisible(cur) and not user32.IsIconic(cur):
            if is_window_cloaked(cur_int):
                cur = user32.GetWindow(cur, GW_HWNDPREV)
                continue
            if target_pids:
                c_pid = wt.DWORD()
                user32.GetWindowThreadProcessId(cur, ctypes.byref(c_pid))
                if int(c_pid.value) in target_pids:
                    cur = user32.GetWindow(cur, GW_HWNDPREV)
                    continue
            cls = _get_class_name(cur_int)
            # Ignore invisible desktop/tooltip/IME helper windows
            if cls not in (
                "tooltips_class32",
                "IME",
                "MSCTFIME UI",
                "Windows.UI.Core.CoreWindow",
                "ApplicationFrameWindow",
            ):
                r = get_window_rect(cur_int)
                if r and (r[2] - r[0]) > 40 and (r[3] - r[1]) > 24:
                    if _is_rects_overlapping(r, badge_rect):
                        return True
        cur = user32.GetWindow(cur, GW_HWNDPREV)
    return False


def compute_badge_geometry(
    win_rect: tuple[int, int, int, int],
    dpi_scale: float,
    badge_w_phys: int,
    badge_h_phys: int,
    x_offset_from_right: int,
    y_offset_from_top: int,
) -> tuple[int, int, int, int]:
    """
    Compute top-right anchored badge rect (physical pixels) inside Codex titlebar
    left of the minimize button. Offsets are specified in logical (96-DPI) pixels.
    Clamps within window horizontal bounds.
    """
    left, top, right, _bottom = win_rect
    x = right - round(x_offset_from_right * dpi_scale) - badge_w_phys
    y = top + round(y_offset_from_top * dpi_scale)
    available_w = right - left
    if available_w <= badge_w_phys:
        x = left
    else:
        min_x = left + min(round(12 * dpi_scale), available_w - badge_w_phys)
        max_x = right - badge_w_phys
        x = max(min_x, min(x, max_x))
    return (x, y, x + badge_w_phys, y + badge_h_phys)


def physical_to_logical(x_phys: int, y_phys: int, dpr: float) -> tuple[int, int]:
    """Convert Win32 physical screen coordinates to Qt logical coordinates."""
    scale = dpr if dpr and dpr > 0 else 1.0
    return (round(x_phys / scale), round(y_phys / scale))


def raise_topmost_keep_geom(hwnd: int) -> None:
    """Keep overlay topmost without stealing focus or overriding Qt's DPI geometry."""
    if not hwnd:
        return
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def set_foreground_window(hwnd: int) -> bool:
    if not hwnd:
        return False
    try:
        return bool(user32.SetForegroundWindow(hwnd))
    except Exception:
        return False


def apply_overlay_exstyle(hwnd: int) -> None:
    if not hwnd:
        return
    ex = _GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    ex |= WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    _SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)


def apply_win11_round_and_acrylic(hwnd: int, acrylic: bool = True) -> None:
    if not hwnd:
        return
    try:
        corner = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(corner), ctypes.sizeof(corner)
        )
    except Exception:
        pass
    if acrylic:
        try:
            backdrop = ctypes.c_int(DWMSBT_TRANSIENTWINDOW)
            dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(backdrop), ctypes.sizeof(backdrop)
            )
        except Exception:
            pass


def raise_topmost_noactivate(hwnd: int, x: int, y: int, w: int, h: int) -> None:
    if not hwnd:
        return
    user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)


class CodexWindowTracker:
    """Finds and tracks the primary visible OpenAI.Codex window."""

    def __init__(self) -> None:
        self._pids: set[int] = set()
        self._last_pid_scan = 0.0
        self._hwnd: int | None = None

    def refresh_pids(self, force: bool = False) -> set[int]:
        now = time.monotonic()
        if force or (now - self._last_pid_scan) >= 1.5:
            found = get_codex_desktop_pids()
            if found is not None:
                self._pids = found
            self._last_pid_scan = now
        return self._pids

    def has_codex_process(self, force: bool = False) -> bool | None:
        now = time.monotonic()
        if force or (now - self._last_pid_scan) >= 1.5:
            found = get_codex_desktop_pids()
            self._last_pid_scan = now
            if found is None:
                return None
            self._pids = found
        return bool(self._pids)

    def find_main_window(self) -> int | None:
        pids = self.refresh_pids()
        if not pids:
            self._hwnd = None
            return None

        if self._hwnd and user32.IsWindow(self._hwnd):
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(self._hwnd, ctypes.byref(pid))
            if (
                pid.value in pids
                and user32.IsWindowVisible(self._hwnd)
                and not is_window_cloaked(self._hwnd)
            ):
                r = get_window_rect(self._hwnd)
                if r and (r[2] - r[0]) >= 320 and (r[3] - r[1]) >= 220:
                    return self._hwnd

        candidates: list[tuple[int, int]] = []

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd) or is_window_cloaked(int(hwnd)):
                return True
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in pids:
                return True
            if user32.GetWindowTextLengthW(hwnd) <= 0:
                return True
            r = get_window_rect(hwnd)
            if not r:
                return True
            w, h = r[2] - r[0], r[3] - r[1]
            if w < 320 or h < 220:
                return True
            candidates.append((w * h, int(hwnd)))
            return True

        try:
            user32.EnumWindows(EnumWindowsProc(callback), 0)
        except Exception:
            return None

        if not candidates:
            self._hwnd = None
            return None
        candidates.sort(reverse=True)
        self._hwnd = candidates[0][1]
        return self._hwnd

    def get_dpi_scale(self, hwnd: int) -> float:
        try:
            dpi = user32.GetDpiForWindow(hwnd)
            if dpi > 0:
                return dpi / 96.0
        except Exception:
            pass
        return 1.0

    def is_minimized(self, hwnd: int) -> bool:
        try:
            return bool(user32.IsIconic(hwnd))
        except Exception:
            return False


def acquire_single_instance_mutex(name: str) -> wt.HANDLE | None:
    handle = kernel32.CreateMutexW(None, False, name)
    if handle and kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle


def release_mutex(handle: wt.HANDLE | None) -> None:
    if handle:
        try:
            kernel32.CloseHandle(handle)
        except Exception:
            pass
