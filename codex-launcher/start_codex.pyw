# -*- coding: utf-8 -*-
"""
Лаунчер OpenAI.Codex (ChatGPT.exe MSIX) с полным выходом по крестику (X):
- Запускает актуальный app\\ChatGPT.exe из пакета OpenAI.Codex.
- Сворачивание на панель задач (_) оставляет окно видимым -> приложение работает.
- Нажатие крестика (X) скрывает окно в трей -> как только видимых окон нет >= 2.5с,
  лаунчер завершает ChatGPT.exe и дочерние процессы OpenAI\\Codex\\bin (codex.exe и др.).
"""

import argparse
import ctypes
import ctypes.wintypes
import glob
import json
import os
import re
import subprocess
import sys
import time

DIR_PATH = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(DIR_PATH, "launcher.log")
LIMITS_SCRIPT = os.path.normpath(os.path.join(DIR_PATH, "..", "codex-limits", "codex_limits.pyw"))
SLOTS_SWITCH_LOCK = os.path.join(os.path.expanduser("~"), ".codex-slots", "switch.lock")
SWITCH_LOCK_TTL_SEC = 35.0
LAUNCHER_MUTEX_NAME = "Local\\RedmiBook_CodexLauncher"
ERROR_ALREADY_EXISTS = 183
CREATE_NO_WINDOW = 0x08000000


def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] [CodexLauncher] {msg}\n")
    except Exception:
        pass


def find_codex_exe() -> str | None:
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-AppxPackage OpenAI.Codex | Select-Object -First 1).InstallLocation",
            ],
            creationflags=CREATE_NO_WINDOW,
            stderr=subprocess.DEVNULL,
            timeout=12,
        ).decode("utf-8", errors="ignore").strip()
        if out:
            cand = os.path.join(out, "app", "ChatGPT.exe")
            if os.path.exists(cand):
                return cand
    except Exception:
        pass
    matches = sorted(glob.glob(r"C:\Program Files\WindowsApps\OpenAI.Codex_*\app\ChatGPT.exe"), reverse=True)
    if matches:
        return matches[0]
    return None


def _get_codex_msix_pids() -> set[int] | None:
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name='ChatGPT.exe'\" | "
                "Where-Object { $_.ExecutablePath -like '*\\WindowsApps\\OpenAI.Codex_*\\app\\ChatGPT.exe' } | "
                "Select-Object -ExpandProperty ProcessId",
            ],
            creationflags=CREATE_NO_WINDOW,
            stderr=subprocess.DEVNULL,
            timeout=12,
        ).decode("utf-8", errors="ignore")
        return {int(line.strip()) for line in out.splitlines() if line.strip().isdigit()}
    except Exception:
        return None


def is_codex_running() -> bool | None:
    pids = _get_codex_msix_pids()
    if pids is None:
        return None
    return bool(pids)


def has_visible_codex_window() -> bool:
    pids = _get_codex_msix_pids()
    if pids is None:
        return True
    if not pids:
        return False

    user32 = ctypes.windll.user32
    found = [False]
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    found[0] = True
                    return False
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(callback), 0)
    except Exception:
        return True
    return found[0]


_CODEX_HELPERS = frozenset({
    "chatgpt.exe",
    "codex.exe",
    "codex-code-mode-host.exe",
    "codex-command-runner.exe",
    "codex-windows-sandbox-setup.exe",
    "rg.exe",
    "node.exe",
    "node_repl.exe",
})

_CODEX_GLOBAL_VALUE_FLAGS = frozenset({
    "-c", "--config", "-m", "--model", "-p", "--profile",
    "-C", "--cd", "-s", "--sandbox", "-a", "--ask-for-approval",
    "--enable", "--disable", "--add-dir", "--image", "-i",
    "--local-provider", "--color", "--output-schema", "-o", "--output-last-message",
})


def _parse_win_cmdline(cmdline: str) -> list[str]:
    if not cmdline:
        return []
    argc = ctypes.c_int(0)
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    shell32.CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    ptr = shell32.CommandLineToArgvW(str(cmdline), ctypes.byref(argc))
    if not ptr:
        return []
    try:
        return [ptr[i] for i in range(argc.value)]
    finally:
        kernel32.LocalFree(ptr)


def _is_codex_exec_command(exe_path: str, cmdline: str) -> bool:
    """Return True if process is a standalone `codex exec` CLI invocation."""
    name = os.path.basename(exe_path or "").lower()
    if name != "codex.exe":
        return False
    if not isinstance(cmdline, str) or not cmdline.strip():
        return False
    argv = _parse_win_cmdline(cmdline)
    if len(argv) < 2:
        return False
    i = 1
    while i < len(argv):
        tok = argv[i]
        if tok == "--":
            return False
        if tok.startswith("-"):
            if "=" in tok:
                i += 1
                continue
            if tok in _CODEX_GLOBAL_VALUE_FLAGS:
                i += 2
                continue
            i += 1
            continue
        return tok.lower() == "exec"
    return False


_CODEX_MSIX_DIR_RE = re.compile(r"\\windowsapps\\openai\.codex_[^\\]+\\")


def _is_codex_helper_path(exe_path: str) -> bool:
    if not isinstance(exe_path, str) or not exe_path:
        return False
    pl = exe_path.lower().replace("/", "\\")
    name = os.path.basename(pl)
    if name not in _CODEX_HELPERS:
        return False
    return bool(_CODEX_MSIX_DIR_RE.search(pl)) or ("\\appdata\\local\\openai\\codex\\" in pl)


def _is_protected_codex_root(exe_path: str, cmdline: object) -> bool:
    """Fail-closed protection: spare `codex exec` and any `codex.exe` with missing/ambiguous CommandLine."""
    if os.path.basename(exe_path or "").lower() != "codex.exe":
        return False
    if not isinstance(cmdline, str) or not cmdline.strip():
        return True
    argv = _parse_win_cmdline(cmdline)
    if len(argv) < 2:
        return True
    return _is_codex_exec_command(exe_path, cmdline)


def _norm_exe_path(path: str) -> str:
    return os.path.normcase(os.path.normpath(path.replace("/", "\\")))


def _parse_positive_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        iv = int(value)
    except (TypeError, ValueError):
        return None
    return iv if iv > 0 else None


def select_codex_targets_to_kill(rows: list[dict]) -> list[tuple[int, int | None, str]]:
    """Return `(pid, creation_filetime, exe_path)` candidates, sparing `codex exec`, ambiguous `codex.exe`, and descendants."""
    children: dict[int, list[int]] = {}
    protected: set[int] = set()
    candidates: list[tuple[int, int | None, str]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        pid_int = _parse_positive_int(row.get("ProcessId"))
        if pid_int is None:
            continue
        ppid_int = _parse_positive_int(row.get("ParentProcessId"))
        if ppid_int is not None:
            children.setdefault(ppid_int, []).append(pid_int)
        exe_path = row.get("ExecutablePath") if isinstance(row.get("ExecutablePath"), str) else ""
        cmdline = row.get("CommandLine")
        if _is_protected_codex_root(exe_path, cmdline):
            protected.add(pid_int)
        elif _is_codex_helper_path(exe_path):
            cft = _parse_positive_int(row.get("CreationFileTime"))
            candidates.append((pid_int, cft, exe_path))

    # Protect transitive descendants of any standalone `codex exec` or ambiguous `codex.exe`.
    stack = list(protected)
    while stack:
        cur = stack.pop()
        for child_pid in children.get(cur, ()):
            if child_pid not in protected:
                protected.add(child_pid)
                stack.append(child_pid)

    return [item for item in candidates if item[0] not in protected]


def select_codex_pids_to_kill(rows: list[dict]) -> list[int]:
    """Select OpenAI.Codex desktop/helper PIDs to stop, sparing `codex exec`, ambiguous `codex.exe`, and descendants."""
    return [pid for pid, _cft, _exe in select_codex_targets_to_kill(rows)]


def _query_codex_process_rows() -> list[dict] | None:
    ps_cmd = (
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        "$procs = @(Get-CimInstance Win32_Process -ErrorAction Stop | ForEach-Object { "
        "$cft = $null; "
        "if ($_.CreationDate) { "
        "try { "
        "$cimFt = $_.CreationDate.ToUniversalTime().ToFileTimeUtc(); "
        "$proc = [System.Diagnostics.Process]::GetProcessById([int]$_.ProcessId); "
        "try { "
        "$exactFt = $proc.StartTime.ToUniversalTime().ToFileTimeUtc(); "
        "if ([int64]($exactFt - ($exactFt % 10)) -eq [int64]$cimFt) { $cft = $exactFt } "
        "} finally { $proc.Dispose() } "
        "} catch { $cft = $null } "
        "} "
        "[pscustomobject]@{ ProcessId = $_.ProcessId; ParentProcessId = $_.ParentProcessId; "
        "ExecutablePath = $_.ExecutablePath; CommandLine = $_.CommandLine; CreationFileTime = $cft } "
        "}); "
        "ConvertTo-Json -InputObject $procs -Compress"
    )
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            creationflags=CREATE_NO_WINDOW,
            stderr=subprocess.DEVNULL,
            timeout=12,
        ).decode("utf-8", errors="strict").lstrip("\ufeff").strip()
        if not out:
            return None
        data = json.loads(out)
        if isinstance(data, dict):
            return [data]
        if isinstance(data, list):
            return data
        return None
    except Exception:
        return None


PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
ERROR_INVALID_PARAMETER = 87


def _query_handle_identity(kernel32: ctypes.WinDLL, handle: int) -> tuple[int, str] | None:
    ft_create = ctypes.wintypes.FILETIME()
    ft_exit = ctypes.wintypes.FILETIME()
    ft_kernel = ctypes.wintypes.FILETIME()
    ft_user = ctypes.wintypes.FILETIME()
    if not kernel32.GetProcessTimes(
        handle,
        ctypes.byref(ft_create),
        ctypes.byref(ft_exit),
        ctypes.byref(ft_kernel),
        ctypes.byref(ft_user),
    ):
        return None
    creation_ft = (int(ft_create.dwHighDateTime) << 32) | int(ft_create.dwLowDateTime)
    buf_len = ctypes.wintypes.DWORD(32768)
    buf = ctypes.create_unicode_buffer(buf_len.value)
    if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
        return None
    return creation_ft, buf.value


def terminate_verified_process(pid: int, expected_creation_ft: int | None, expected_exe_path: str) -> bool:
    """Open handle to `pid`, verify exact CreationFileTime + image path while pinned, then terminate."""
    if expected_creation_ft is None or expected_creation_ft <= 0 or not expected_exe_path:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
    kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(ctypes.wintypes.FILETIME),
        ctypes.POINTER(ctypes.wintypes.FILETIME),
        ctypes.POINTER(ctypes.wintypes.FILETIME),
        ctypes.POINTER(ctypes.wintypes.FILETIME),
    ]
    kernel32.GetProcessTimes.restype = ctypes.wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.wintypes.DWORD,
        ctypes.wintypes.LPWSTR,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = ctypes.wintypes.DWORD
    kernel32.TerminateProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.UINT]
    kernel32.TerminateProcess.restype = ctypes.wintypes.BOOL
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    kernel32.CloseHandle.restype = ctypes.wintypes.BOOL

    handle = kernel32.OpenProcess(
        PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
        False,
        int(pid),
    )
    if not handle:
        err = ctypes.get_last_error()
        # Process already exited cleanly before OpenProcess
        return err == ERROR_INVALID_PARAMETER
    try:
        # Process already signaled/exited (e.g. parent exited or handle held by caller)
        if kernel32.WaitForSingleObject(handle, 0) == WAIT_OBJECT_0:
            return True
        ident = _query_handle_identity(kernel32, handle)
        if ident is None:
            return False
        actual_cft, actual_exe = ident
        if actual_cft != int(expected_creation_ft):
            log(f"[WARN] Пропуск PID {pid}: несовпадение CreationFileTime (ожидалось {expected_creation_ft}, фактически {actual_cft}).")
            return False
        if _norm_exe_path(actual_exe) != _norm_exe_path(expected_exe_path):
            log(f"[WARN] Пропуск PID {pid}: несовпадение ExecutablePath ({actual_exe}).")
            return False
        if kernel32.TerminateProcess(handle, 1):
            return True
        # Concurrent exit on the verified handle: TerminateProcess fails with ERROR_ACCESS_DENIED
        # slightly before the kernel signals the process object.
        return kernel32.WaitForSingleObject(handle, 1000) == WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


def are_codex_helpers_running() -> bool | None:
    """Check whether any allowed OpenAI.Codex desktop or helper processes (excluding `codex exec`) remain running."""
    rows = _query_codex_process_rows()
    if rows is None:
        return None
    return bool(select_codex_targets_to_kill(rows))


def kill_codex_processes() -> bool:
    rows = _query_codex_process_rows()
    if rows is None:
        return False
    targets = select_codex_targets_to_kill(rows)
    if not targets:
        return True
    all_ok = True
    for pid, creation_ft, exe_path in targets:
        try:
            if not terminate_verified_process(pid, creation_ft, exe_path):
                all_ok = False
        except Exception:
            all_ok = False
    return all_ok


def _acquire_launcher_mutex() -> ctypes.wintypes.HANDLE | None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = ctypes.wintypes.HANDLE
    kernel32.GetLastError.argtypes = []
    kernel32.GetLastError.restype = ctypes.wintypes.DWORD
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
    h = kernel32.CreateMutexW(None, False, LAUNCHER_MUTEX_NAME)
    if h and kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(h)
        return None
    return h


def _release_launcher_mutex(handle: ctypes.wintypes.HANDLE | None) -> None:
    if not handle:
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
        kernel32.CloseHandle(handle)
    except Exception:
        pass


STILL_ACTIVE = 259


def _is_pid_dead(pid: int | None) -> bool:
    """Return True only when Windows positively confirms `pid` does not exist or has exited."""
    if pid is None or isinstance(pid, bool) or int(pid) <= 0:
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
        kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = ctypes.wintypes.BOOL
        kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ctypes.get_last_error() == ERROR_INVALID_PARAMETER
        try:
            exit_code = ctypes.wintypes.DWORD(STILL_ACTIVE)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value != STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def _parse_switch_lock_record(lock_path: str) -> tuple[float | None, str, int | None]:
    """Read timestamp, optional owner token, and optional PID from switch.lock."""
    with open(lock_path, "r", encoding="utf-8") as f:
        raw = f.read().strip()
    if not raw:
        return os.path.getmtime(lock_path), "", None
    if raw.startswith("{"):
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return None, "", None
        ts = float(parsed["ts"]) if "ts" in parsed else os.path.getmtime(lock_path)
        pid_raw = parsed.get("pid")
        pid = _parse_positive_int(pid_raw) if pid_raw is not None else None
        return ts, str(parsed.get("owner") or ""), pid
    return float(raw), "", None


def _parse_switch_lock(lock_path: str) -> tuple[float | None, str]:
    ts, owner, _pid = _parse_switch_lock_record(lock_path)
    return ts, owner


def is_switch_in_progress(lock_path: str = SLOTS_SWITCH_LOCK, ttl_sec: float = SWITCH_LOCK_TTL_SEC) -> bool:
    """Return True if codex-limits is actively restarting Codex to switch accounts."""
    if not os.path.exists(lock_path):
        return False
    try:
        ts, owner, pid = _parse_switch_lock_record(lock_path)
        if ts is None:
            return False
    except FileNotFoundError:
        return False
    except Exception:
        try:
            ts, owner, pid = os.path.getmtime(lock_path), "", None
        except Exception:
            return False
    dead_owner = pid is not None and _is_pid_dead(pid)
    age = time.time() - ts
    # Treat backward clock jumps (age < 0) as active so live locks are never removed prematurely
    if not dead_owner and age <= ttl_sec:
        return True
    try:
        cur_ts, cur_owner, cur_pid = _parse_switch_lock_record(lock_path)
        if cur_ts == ts and cur_owner == owner and cur_pid == pid:
            os.remove(lock_path)
    except Exception:
        pass
    return False


def _resolve_pythonw() -> str:
    exe = sys.executable or "pythonw.exe"
    if exe.lower().endswith("python.exe"):
        cand = exe[:-10] + "pythonw.exe"
        if os.path.isfile(cand):
            return cand
    return exe


def start_limits_overlay() -> subprocess.Popen | None:
    if not os.path.isfile(LIMITS_SCRIPT):
        return None
    try:
        py = _resolve_pythonw()
        proc = subprocess.Popen(
            [py, LIMITS_SCRIPT],
            cwd=os.path.dirname(LIMITS_SCRIPT),
            creationflags=CREATE_NO_WINDOW,
        )
        log(f"Запущен оверлей лимитов (pid={proc.pid}).")
        return proc
    except Exception as exc:
        log(f"[WARN] Не удалось запустить оверлей лимитов: {exc}")
        return None


def stop_limits_overlay(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3.0)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="OpenAI.Codex launcher with full exit on window close (X)")
    parser.add_argument("--allow-tray", action="store_true", help="Do not kill background processes on window close")
    parser.add_argument("--no-limits", action="store_true", help="Do not start the floating Codex Limits overlay")
    args, unknown_args = parser.parse_known_args()

    exe_path = find_codex_exe()
    if not exe_path:
        log("[ERROR] Не найден OpenAI.Codex\\app\\ChatGPT.exe.")
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                "Не удалось найти установленный OpenAI.Codex (app\\ChatGPT.exe).",
                "Codex Launcher — Ошибка",
                0x10,
            )
        except Exception:
            pass
        return 1

    mutex = _acquire_launcher_mutex()
    if mutex is None:
        log("Лаунчер уже запущен — активируем существующее окно без создания второго наблюдателя.")
        subprocess.Popen([exe_path, *unknown_args])
        return 0

    try:
        log(f"Запуск: {exe_path}")
        proc = subprocess.Popen([exe_path, *unknown_args])
        limits_proc = None if args.no_limits else start_limits_overlay()

        if args.allow_tray:
            try:
                proc.wait()
            finally:
                stop_limits_overlay(limits_proc)
            log("Завершено (режим --allow-tray).")
            return 0

        seen_visible = False
        hidden_since = None
        try:
            while True:
                time.sleep(0.5)
                if is_switch_in_progress():
                    seen_visible = False
                    hidden_since = None
                    continue
                running = is_codex_running()
                if running is None:
                    # Transient discovery failure: never treat as clean exit
                    continue
                if not running:
                    # Re-check switch.lock AFTER PowerShell discovery completes to close the TOCTOU window:
                    # SwitchWorker acquires switch.lock strictly before terminating ChatGPT.exe.
                    if is_switch_in_progress():
                        seen_visible = False
                        hidden_since = None
                        continue
                    log("Процессы ChatGPT.exe завершились.")
                    break
                if has_visible_codex_window():
                    seen_visible = True
                    hidden_since = None
                elif seen_visible:
                    if hidden_since is None:
                        hidden_since = time.monotonic()
                    elif time.monotonic() - hidden_since >= 2.5:
                        log("Окно Codex закрыто по крестику (X) — проверяем перед завершением...")
                        time.sleep(1.0)
                        if is_switch_in_progress():
                            seen_visible = False
                            hidden_since = None
                            continue
                        cur_running = is_codex_running()
                        if is_switch_in_progress():
                            seen_visible = False
                            hidden_since = None
                            continue
                        if cur_running is False:
                            log("Процессы ChatGPT.exe уже завершились.")
                            break
                        if cur_running is None or has_visible_codex_window():
                            hidden_since = None
                            continue
                        if is_switch_in_progress():
                            seen_visible = False
                            hidden_since = None
                            continue
                        killed = kill_codex_processes()
                        after = are_codex_helpers_running()
                        if killed and after is False:
                            log("Все процессы OpenAI.Codex и codex.exe выгружены.")
                        else:
                            log(f"[WARN] Завершение Codex не подтверждено (killed={killed}, remaining={after}).")
                        break
        finally:
            stop_limits_overlay(limits_proc)
    finally:
        _release_launcher_mutex(mutex)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
