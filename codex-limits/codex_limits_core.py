# -*- coding: utf-8 -*-
"""
Core backend for Codex Limits overlay:
- Isolated 5-slot credential storage in %USERPROFILE%\\.codex-slots\\ (outside git repo)
- Queries rate limits via bundled codex.exe app-server (account/read, account/rateLimits/read)
- Never logs or persists raw OAuth tokens or email addresses in slots.json
- Atomic account switching with backup/rollback and switch.lock coordination for start_codex.pyw
"""

from __future__ import annotations

import ctypes
import glob
import hashlib
import json
import math
import os
import queue
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

GMT5_TZ = timezone(timedelta(hours=5))

CREATE_NO_WINDOW = 0x08000000
MAX_SLOTS = 5
DEFAULT_REFRESH_INTERVAL_SEC = 900
DEFAULT_INACTIVE_REFRESH_INTERVAL_SEC = 1800
DEFAULT_PANEL_OPEN_REFRESH_AGE_SEC = 300
DEFAULT_SWITCH_LOCK_TTL_SEC = 35.0
DEFAULT_X_OFFSET_FROM_RIGHT = 171
DEFAULT_Y_OFFSET_FROM_TOP = 11
_LEGACY_DEFAULT_BADGE_POSITIONS = {(186, 6), (186, 11)}
MAX_LOG_BYTES = 256 * 1024
DEFAULT_LABELS = [
    "Codex (основной)",
    "Codex (2)",
    "Codex (3)",
    "Codex (4)",
    "Codex (5)",
]

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_BEARER_RE = re.compile(r"((?:Bearer|Basic)\s+)[^\s,;\"']+", re.IGNORECASE)
_AUTH_HDR_RE = re.compile(r"(Authorization\s*:\s*)[^\r\n,;\"']+", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b")
_OPENAI_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b")
_STRUCTURED_SECRET_RE = re.compile(
    r'(["\']?\b(?:refresh_token|access_token|id_token|token|client_secret|secret|password|'
    r'api_key|apikey|authorization|account_id|accountid|user_id|userid|session_id|sessionid|email)\b["\']?'
    r'\s*[:=]\s*)(?:"[^"]*"|\'[^\']*\'|[^\s,;}&]+)',
    re.IGNORECASE,
)
_FP_HEX_RE = re.compile(r"^[0-9a-f]{1,32}$")
_KNOWN_PLANS = frozenset({"plus", "pro", "team", "business", "enterprise", "free", "go", "edu"})
_LOG_LOCK = threading.Lock()
_LAST_LOG_ERROR = ""


def sanitize_text(text: str, max_len: int = 140) -> str:
    """Strip emails, JWTs, API keys, Authorization/Bearer headers, and structured credential/ID fields."""
    if not text:
        return ""
    s = str(text).strip()
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = _AUTH_HDR_RE.sub(r"\1<redacted>", s)
    s = _BEARER_RE.sub(r"\1<redacted>", s)
    s = _JWT_RE.sub("<redacted-jwt>", s)
    s = _OPENAI_KEY_RE.sub("<redacted-key>", s)
    s = _EMAIL_RE.sub("<redacted-email>", s)
    s = _STRUCTURED_SECRET_RE.sub(r"\1<redacted>", s)
    s = re.sub(r"\s+", " ", s)
    if len(s) > max_len:
        s = s[: max_len - 1] + "…"
    return s


SUPPORTED_LANGUAGES = ("ru", "en")
DEFAULT_LANGUAGE = "en"


def normalize_language(lang: str | None) -> str:
    low = (lang or "").strip().lower()
    return low if low in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


_BACKEND_ERROR_EN = {
    "Ошибка чтения лимитов": "Failed to read rate limits",
    "Ошибка чтения аккаунта": "Failed to read account",
    "Требуется повторный вход": "Sign-in required",
    "Превышен лимит запросов": "Rate limit exceeded",
    "Таймаут ответа от codex.exe": "codex.exe response timed out",
    "Ошибка сети при опросе лимитов": "Network error reading limits",
    "Некорректный ответ от codex.exe": "Invalid response from codex.exe",
    "В выбранном слоте нет входа": "Selected slot is not signed in",
    "Файл входа пуст или слишком велик": "Auth file is empty or too large",
    "Файл входа повреждён": "Auth file is corrupted",
    "Файл входа повреждён (невалидный JSON)": "Auth file is corrupted (invalid JSON)",
    "Файл входа имеет неверный формат": "Auth file has invalid format",
    "Поле tokens в файле входа пусто или повреждено": "Auth file tokens field is empty or invalid",
    "В поле tokens отсутствуют учётные данные": "Auth file tokens field is missing credentials",
    "Неизвестный формат файла входа": "Unknown auth file format",
    "Некорректный статус доступности": "Invalid availability status",
    "Некорректный формат лимитов": "Invalid rate limit format",
    "Лимиты не получены": "Rate limits unavailable",
    "Не найден codex.exe": "codex.exe not found",
    "Ошибка инициализации app-server": "app-server initialization failed",
    "Незавершённое закрытие процесса codex.exe": "codex.exe did not close cleanly",
    "Не удалось удалить журнал транзакции": "Failed to remove transaction journal",
    "Неопределённое состояние после прерванного переключения": "Uncertain state after interrupted switch",
    "Неверный номер слота": "Invalid slot number",
    "Предыдущее переключение не завершено — требуется восстановление": "Previous switch incomplete — recovery required",
    "Переключение применено, но очистка журнала не завершена — требуется восстановление": "Switch applied, but journal cleanup failed — recovery required",
    "Вход не завершился": "Sign-in did not complete",
    "Вход отменён": "Sign-in cancelled",
    "Истекло время ожидания входа (5 мин)": "Sign-in timed out (5 min)",
    "Не найден OpenAI.Codex (ChatGPT.exe)": "OpenAI.Codex (ChatGPT.exe) not found",
    "Другое переключение уже выполняется": "Another switch is already in progress",
    "Не удалось остановить текущий Codex": "Failed to stop running Codex",
    "Потеряна блокировка переключения": "Switch lock was lost",
    "Аккаунт переключён, но окно Codex не появилось": "Account switched, but Codex window did not appear",
    "Ошибка сети": "Network error",
}

_BACKEND_ERROR_PATTERNS_EN = (
    (re.compile(r"^Поле (.+) в файле входа повреждено$"), r"Field \1 in auth file is invalid"),
    (re.compile(r"^Ошибка запуска codex\.exe \((.+)\)$"), r"Failed to start codex.exe (\1)"),
    (re.compile(r"^Ошибка опроса \((.+)\)$"), r"Query failed (\1)"),
    (re.compile(r"^Сбой восстановления транзакции \((.+)\)$"), r"Transaction recovery failed (\1)"),
    (re.compile(r"^Не удалось сделать резервную копию \((.+)\)$"), r"Failed to create backup (\1)"),
    (re.compile(r"^Ошибка записи журнала транзакции \((.+)\)$"), r"Failed to write transaction journal (\1)"),
    (re.compile(r"^Ошибка отката \((.+)\)$"), r"Rollback failed (\1)"),
    (re.compile(r"^Ошибка переключения \((.+)\)$"), r"Switch failed (\1)"),
    (re.compile(r"^Ошибка входа \((.+)\)$"), r"Sign-in failed (\1)"),
)


def translate_backend_message(message: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Translate fixed Russian backend diagnostics into English when lang == 'en'."""
    if not message or normalize_language(lang) != "en":
        return message
    if "; " in message:
        parts = [translate_backend_message(part, lang="en") for part in message.split("; ")]
        return "; ".join(parts)
    direct = _BACKEND_ERROR_EN.get(message)
    if direct is not None:
        return direct
    for pattern, repl in _BACKEND_ERROR_PATTERNS_EN:
        if pattern.match(message):
            return pattern.sub(repl, message)
    return message


def classify_rpc_error(message: str, fallback: str = "Ошибка чтения лимитов") -> str:
    """Map raw RPC/CLI error strings to safe fixed Russian diagnostics."""
    low = (message or "").lower()
    if any(k in low for k in ("authentication required", "not logged", "unauthorized", "invalid_grant", "sign in")):
        return "Требуется повторный вход"
    if any(k in low for k in ("rate limit", "too many requests", "429")):
        return "Превышен лимит запросов"
    if any(k in low for k in ("timeout", "timed out")):
        return "Таймаут ответа от codex.exe"
    if any(k in low for k in ("connection", "network", "dns", "refused", "unreachable", "offline")):
        return "Ошибка сети при опросе лимитов"
    if any(k in low for k in ("json", "parse", "decode")):
        return "Некорректный ответ от codex.exe"
    return fallback


def hash_identifier(value: str | None) -> str:
    """Return short irreversible SHA-256 fingerprint for deduplicating/matching accounts."""
    if not value:
        return ""
    norm = str(value).strip().lower().encode("utf-8", errors="ignore")
    return hashlib.sha256(norm).hexdigest()[:16]


def default_codex_home() -> str:
    return os.path.join(os.path.expanduser("~"), ".codex")


def default_slots_root() -> str:
    return os.path.join(os.path.expanduser("~"), ".codex-slots")


def find_codex_cli_exe() -> str | None:
    """Locate bundled codex.exe from OpenAI.Codex desktop installation."""
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        pattern = os.path.join(local_app_data, "OpenAI", "Codex", "bin", "*", "codex.exe")
        matches = sorted(
            glob.glob(pattern),
            key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0,
            reverse=True,
        )
        for m in matches:
            if os.path.isfile(m):
                return m
    found = shutil.which("codex")
    if found and os.path.isfile(found):
        return found
    return None


def find_codex_desktop_exe() -> str | None:
    """Locate OpenAI.Codex MSIX app\\ChatGPT.exe."""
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
            if os.path.isfile(cand):
                return cand
    except Exception:
        pass
    matches = sorted(glob.glob(r"C:\Program Files\WindowsApps\OpenAI.Codex_*\app\ChatGPT.exe"), reverse=True)
    for m in matches:
        if os.path.isfile(m):
            return m
    return None


@dataclass
class LimitWindow:
    used_percent: int
    window_mins: int
    resets_at: int | None

    @property
    def is_five_hour(self) -> bool:
        return 240 <= self.window_mins <= 360

    @property
    def is_weekly(self) -> bool:
        return 9000 <= self.window_mins <= 11520


@dataclass
class SlotStatus:
    slot_id: int
    label: str
    signed_in: bool = False
    is_active: bool = False
    plan_type: str = ""
    primary: LimitWindow | None = None
    secondary: LimitWindow | None = None
    ordinary_usage_allowed: bool = True
    spend_control_reached: bool = False
    rate_limit_reached_type: str | None = None
    account_fingerprint: str = ""
    updated_at: float | None = None
    error: str = ""
    loading: bool = False
    logging_in: bool = False
    duplicate_of: int | None = None

    @property
    def state(self) -> str:
        if self.logging_in:
            return "logging_in"
        if not self.signed_in:
            return "empty"
        if self.error:
            return "error" if (not self.primary and not self.secondary) else "unknown"
        if not self.ordinary_usage_allowed or self.spend_control_reached or self.rate_limit_reached_type:
            return "exhausted"
        pcts = [w.used_percent for w in (self.primary, self.secondary) if w is not None]
        if not pcts:
            return "unknown"
        max_pct = max(pcts)
        if max_pct >= 100:
            return "exhausted"
        if max_pct >= 80:
            return "warn"
        return "free"


@dataclass
class UiConfig:
    x_offset_from_right: int = DEFAULT_X_OFFSET_FROM_RIGHT
    y_offset_from_top: int = DEFAULT_Y_OFFSET_FROM_TOP
    refresh_interval_sec: int = DEFAULT_REFRESH_INTERVAL_SEC
    inactive_refresh_interval_sec: int = DEFAULT_INACTIVE_REFRESH_INTERVAL_SEC
    display_mode: str = "remaining"  # "remaining" | "used"
    language: str = DEFAULT_LANGUAGE  # "en" | "ru"


def _atomic_write_bytes(target_path: str, data: bytes) -> None:
    parent = os.path.dirname(os.path.abspath(target_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", dir=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp_path, target_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def _atomic_copy_file(src: str, dst: str) -> None:
    with open(src, "rb") as f:
        data = f.read()
    _atomic_write_bytes(dst, data)


def _atomic_write_json(target_path: str, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    _atomic_write_bytes(target_path, raw)


def _parse_pct(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        f = float(val)
    except Exception:
        return None
    if not math.isfinite(f):
        return None
    return max(0, min(100, int(round(f))))


def _parse_window(raw: Any) -> LimitWindow | None:
    if not isinstance(raw, dict):
        return None
    if "usedPercent" not in raw:
        return None
    pct = _parse_pct(raw.get("usedPercent"))
    if pct is None:
        return None
    try:
        mins = int(raw.get("windowDurationMins") or 0)
    except Exception:
        mins = 0
    resets_raw = raw.get("resetsAt")
    resets_at: int | None
    try:
        resets_at = int(resets_raw) if resets_raw is not None and not isinstance(resets_raw, bool) else None
    except Exception:
        resets_at = None
    return LimitWindow(
        used_percent=pct,
        window_mins=mins,
        resets_at=resets_at,
    )


def _parse_strict_bool(val: Any) -> bool | None:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    return None


def validate_auth_file(path: str) -> tuple[bool, str]:
    """Validate that an auth.json file matches a supported Codex credential shape."""
    if not os.path.isfile(path):
        return False, "В выбранном слоте нет входа"
    try:
        size = os.path.getsize(path)
        if size <= 0 or size > 256 * 1024:
            return False, "Файл входа пуст или слишком велик"
        with open(path, "rb") as f:
            raw = f.read()
        if b"\x00" in raw:
            return False, "Файл входа повреждён"
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return False, "Файл входа повреждён (невалидный JSON)"
    if not isinstance(data, dict) or not data:
        return False, "Файл входа имеет неверный формат"
    has_recognized_shape = False
    if "tokens" in data:
        tokens = data.get("tokens")
        if not isinstance(tokens, dict) or not tokens:
            return False, "Поле tokens в файле входа пусто или повреждено"
        has_token = any(
            isinstance(tokens.get(k), str) and bool(tokens.get(k).strip())
            for k in ("access_token", "refresh_token", "id_token")
        )
        if not has_token:
            return False, "В поле tokens отсутствуют учётные данные"
        has_recognized_shape = True
    for k in ("OPENAI_API_KEY", "access_token", "refresh_token", "id_token"):
        if k in data:
            val = data.get(k)
            if val is None:
                # Official ChatGPT OAuth schema explicitly sets inactive OPENAI_API_KEY to null
                continue
            if not isinstance(val, str) or not val.strip():
                return False, f"Поле {k} в файле входа повреждено"
            has_recognized_shape = True
    if not has_recognized_shape:
        return False, "Неизвестный формат файла входа"
    return True, ""


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def format_plan_label(plan_type: str) -> str:
    if not plan_type:
        return ""
    low = plan_type.strip().lower()
    mapping = {
        "plus": "Plus",
        "pro": "Pro",
        "team": "Team",
        "business": "Business",
        "enterprise": "Enterprise",
        "free": "Free",
        "go": "Go",
        "edu": "Edu",
    }
    return mapping.get(low, plan_type.strip().capitalize()[:12])


def format_updated_time(ts: float | None, tz: timezone = GMT5_TZ) -> str:
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts, tz=tz).strftime("%H:%M")


def log_event(message: str, log_path: str | None = None) -> bool:
    """Append a sanitized operational event line (GMT+5), rotating atomically at MAX_LOG_BYTES."""
    global _LAST_LOG_ERROR
    target = log_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "limits.log")
    clean = sanitize_text(message, max_len=300)
    if not clean:
        return False
    ts = datetime.now(tz=GMT5_TZ).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts} GMT+5] {clean}\n"
    with _LOG_LOCK:
        try:
            parent = os.path.dirname(os.path.abspath(target))
            os.makedirs(parent, exist_ok=True)
            if os.path.isfile(target) and os.path.getsize(target) > MAX_LOG_BYTES:
                with open(target, "r", encoding="utf-8", errors="ignore") as f:
                    tail = f.readlines()[-400:]
                tail.append(line)
                _atomic_write_bytes(target, "".join(tail).encode("utf-8"))
            else:
                with open(target, "a", encoding="utf-8") as f:
                    f.write(line)
            _LAST_LOG_ERROR = ""
            return True
        except Exception as exc:
            _LAST_LOG_ERROR = type(exc).__name__
            return False


def format_reset_eta(resets_at: int | None, now: float | None = None, lang: str = DEFAULT_LANGUAGE) -> str:
    if resets_at is None:
        return ""
    is_en = normalize_language(lang) == "en"
    cur = time.time() if now is None else now
    diff = int(round(resets_at - cur))
    if diff <= 0:
        return "resets now" if is_en else "сброс сейчас"
    if diff < 60:
        return "resets <1m" if is_en else "сброс <1м"
    total_mins = (diff + 30) // 60
    days, rem_mins = divmod(total_mins, 1440)
    hours, mins = divmod(rem_mins, 60)
    if is_en:
        if days > 0:
            if hours > 0:
                return f"resets in {days}d {hours}h"
            return f"resets in {days}d"
        if hours > 0:
            if mins > 0:
                return f"resets in {hours}h {mins:02d}m"
            return f"resets in {hours}h"
        return f"resets in {mins}m"
    if days > 0:
        if hours > 0:
            return f"сброс через {days}д {hours}ч"
        return f"сброс через {days}д"
    if hours > 0:
        if mins > 0:
            return f"сброс через {hours}ч {mins:02d}м"
        return f"сброс через {hours}ч"
    return f"сброс через {mins}м"


def compute_summary(statuses: list[SlotStatus], display_mode: str = "remaining") -> dict[str, Any]:
    signed = [s for s in statuses if s.signed_in]
    free_slots = [s for s in signed if s.state in ("free", "warn")]
    active = next((s for s in statuses if s.is_active), None)
    active_used_pct: int | None = None
    active_pct: int | None = None
    badge_state = "empty"

    if active and active.signed_in:
        if active.primary is not None:
            active_used_pct = active.primary.used_percent
        elif active.secondary is not None:
            active_used_pct = active.secondary.used_percent
        if active_used_pct is not None:
            active_pct = (100 - active_used_pct) if display_mode == "remaining" else active_used_pct
        badge_state = active.state
    elif signed:
        if free_slots:
            badge_state = "free" if any(s.state == "free" for s in free_slots) else "warn"
        elif any(s.state == "exhausted" for s in signed):
            badge_state = "exhausted"
        else:
            badge_state = "error"

    return {
        "free_count": len(free_slots),
        "signed_count": len(signed),
        "total_slots": len(statuses),
        "active_slot_id": active.slot_id if active else None,
        "active_used_pct": active_used_pct,
        "active_pct": active_pct,
        "badge_state": badge_state,
    }


_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ERROR_INVALID_PARAMETER = 87
_STILL_ACTIVE = 259


def _is_pid_dead(pid: int | None) -> bool:
    """Return True only when Windows positively confirms `pid` no longer exists or has exited."""
    if pid is None or isinstance(pid, bool) or int(pid) <= 0:
        return False
    try:
        import ctypes.wintypes as wt

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel32.OpenProcess.restype = wt.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        kernel32.GetExitCodeProcess.restype = wt.BOOL
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        kernel32.CloseHandle.restype = wt.BOOL
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ctypes.get_last_error() == _ERROR_INVALID_PARAMETER
        try:
            exit_code = wt.DWORD(_STILL_ACTIVE)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value != _STILL_ACTIVE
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
        owner = str(parsed.get("owner") or "")
        pid_raw = parsed.get("pid")
        pid: int | None = None
        if pid_raw is not None and not isinstance(pid_raw, bool):
            try:
                iv = int(pid_raw)
                if iv > 0:
                    pid = iv
            except (TypeError, ValueError):
                pid = None
        return ts, owner, pid
    return float(raw), "", None


def _parse_switch_lock_file(lock_path: str) -> tuple[float | None, str]:
    """Read timestamp and optional owner token from switch.lock (supports JSON and legacy float)."""
    ts, owner, _pid = _parse_switch_lock_record(lock_path)
    return ts, owner


def is_switch_lock_active(slots_root: str | None = None, ttl_sec: float = DEFAULT_SWITCH_LOCK_TTL_SEC) -> bool:
    """Shared helper for both codex_limits and start_codex.pyw (TTL, dead-PID, & clock-skew protected)."""
    root = slots_root or default_slots_root()
    lock_path = os.path.join(root, "switch.lock")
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
    # Treat backward clock jumps (age < 0) as active so a live lock is never dropped on NTP/sleep shift
    if not dead_owner and age <= ttl_sec:
        return True
    # Only remove expired/dead-owner lock if owner & timestamp haven't changed since we read it
    try:
        cur_ts, cur_owner, cur_pid = _parse_switch_lock_record(lock_path)
        if cur_ts == ts and cur_owner == owner and cur_pid == pid:
            os.remove(lock_path)
    except OSError:
        pass
    except Exception:
        pass
    return False


class SwitchLock:
    """Ownership-checked switch.lock preventing one caller from deleting another caller's lock."""

    def __init__(self, slots_root: str | None = None) -> None:
        self.slots_root = slots_root or default_slots_root()
        self.path = os.path.join(self.slots_root, "switch.lock")
        self.owner = secrets.token_hex(12)
        self._owned = False

    def _payload(self) -> bytes:
        return json.dumps({"owner": self.owner, "pid": os.getpid(), "ts": time.time()}).encode("utf-8")

    def acquire(self) -> bool:
        os.makedirs(self.slots_root, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, self._payload())
                finally:
                    os.close(fd)
                self._owned = True
                return True
            except FileExistsError:
                # Reap only genuinely expired locks; never clobber a live owner!
                if not is_switch_lock_active(self.slots_root):
                    continue
                self._owned = False
                return False
        self._owned = False
        return False

    def touch(self, retries: int = 5, retry_delay_sec: float = 0.05) -> bool:
        if not self._owned:
            return False
        attempts = max(1, int(retries))
        for attempt in range(attempts):
            try:
                _ts, cur_owner = _parse_switch_lock_file(self.path)
                if cur_owner != self.owner:
                    self._owned = False
                    return False
                _atomic_write_bytes(self.path, self._payload())
                return True
            except OSError:
                # Retry transient Windows sharing violations when launcher/overlay reads switch.lock
                if attempt + 1 < attempts:
                    time.sleep(retry_delay_sec)
                    continue
                return False
            except Exception:
                return False
        return False

    def release(self) -> None:
        if not self._owned:
            return
        try:
            if os.path.exists(self.path):
                _ts, cur_owner = _parse_switch_lock_file(self.path)
                if cur_owner == self.owner:
                    os.remove(self.path)
        except Exception:
            pass
        finally:
            self._owned = False

    def __enter__(self) -> "SwitchLock":
        if not self.acquire():
            raise RuntimeError("switch.lock already held by another operation")
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.release()


def _parse_rpc_response(
    account_msg: dict[str, Any] | None,
    limits_msg: dict[str, Any] | None,
    slot_id: int,
    label: str,
    is_active: bool,
) -> SlotStatus:
    status = SlotStatus(slot_id=slot_id, label=label, is_active=is_active)
    now = time.time()

    if isinstance(account_msg, dict) and "error" not in account_msg:
        res = account_msg.get("result") or {}
        acct = res.get("account")
        if acct is None:
            status.signed_in = False
            status.updated_at = now
            return status
        if isinstance(acct, dict):
            status.signed_in = True
            raw_plan = str(acct.get("planType") or "").strip().lower()
            status.plan_type = raw_plan if raw_plan in _KNOWN_PLANS else ""
            raw_id = res.get("userId") or acct.get("email") or ""
            status.account_fingerprint = hash_identifier(raw_id)
    elif isinstance(account_msg, dict) and "error" in account_msg:
        raw_err = str((account_msg.get("error") or {}).get("message", ""))
        classified = classify_rpc_error(raw_err, fallback="Ошибка чтения аккаунта")
        if classified == "Требуется повторный вход":
            status.signed_in = False
            status.updated_at = now
            return status
        status.error = classified

    if isinstance(limits_msg, dict) and "result" in limits_msg:
        res = limits_msg.get("result") or {}
        rl = res.get("rateLimits") or {}
        status.signed_in = True
        bad_bool = False
        if "ordinaryUsageAllowed" in res and res.get("ordinaryUsageAllowed") is not None:
            parsed_allowed = _parse_strict_bool(res.get("ordinaryUsageAllowed"))
            if parsed_allowed is None:
                bad_bool = True
            else:
                status.ordinary_usage_allowed = parsed_allowed
        if "spendControlReached" in rl and rl.get("spendControlReached") is not None:
            parsed_spend = _parse_strict_bool(rl.get("spendControlReached"))
            if parsed_spend is None:
                bad_bool = True
            else:
                status.spend_control_reached = parsed_spend
        reached = rl.get("rateLimitReachedType")
        status.rate_limit_reached_type = sanitize_text(str(reached), 48) if reached else None
        if not status.plan_type and rl.get("planType"):
            raw_plan = str(rl.get("planType") or "").strip().lower()
            status.plan_type = raw_plan if raw_plan in _KNOWN_PLANS else ""
        if not status.account_fingerprint and res.get("accountId"):
            status.account_fingerprint = hash_identifier(res.get("accountId"))
        raw_p = rl.get("primary")
        raw_s = rl.get("secondary")
        status.primary = _parse_window(raw_p)
        status.secondary = _parse_window(raw_s)
        bad_p = raw_p is not None and status.primary is None
        bad_s = raw_s is not None and status.secondary is None
        status.updated_at = now
        if bad_bool:
            status.error = "Некорректный статус доступности"
        elif bad_p or bad_s:
            status.error = "Некорректный формат лимитов"
        elif status.primary is None and status.secondary is None:
            status.error = "Лимиты не получены"
        else:
            status.error = ""
        return status

    if isinstance(limits_msg, dict) and "error" in limits_msg:
        raw_err = str((limits_msg.get("error") or {}).get("message", ""))
        classified = classify_rpc_error(raw_err, fallback="Ошибка чтения лимитов")
        if classified == "Требуется повторный вход":
            status.signed_in = False
            status.error = ""
        else:
            status.error = classified
        status.updated_at = now
        return status

    if not status.error:
        status.error = "Таймаут ответа от codex.exe"
    status.updated_at = now
    return status


class _JsonRpcStreamReader:
    """Single bounded daemon reader thread per subprocess so timeouts never stack readers or hang close()."""

    def __init__(self, proc: Any) -> None:
        self._proc = proc
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=256)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _enqueue(self, item: dict[str, Any] | None) -> None:
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                pass

    def _loop(self) -> None:
        stream = getattr(self._proc, "stdout", None)
        try:
            while not self._stop.is_set() and stream is not None:
                line = stream.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if isinstance(msg, dict):
                    self._enqueue(msg)
        except Exception:
            pass
        finally:
            self._enqueue(None)

    def read_id(self, target_id: int, deadline: float) -> dict[str, Any] | None:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                msg = self._queue.get(timeout=remaining)
            except queue.Empty:
                return None
            if msg is None:
                return None
            if msg.get("id") == target_id:
                return msg

    def close(self, timeout_sec: float = 0.5) -> bool:
        """
        Bounded close: performs stream.close() off-thread so a held OS pipe writer
        can never block the caller past timeout_sec.
        """
        self._stop.set()
        stream = getattr(self._proc, "stdout", None)
        if stream is not None and hasattr(stream, "close"):
            def _do_close() -> None:
                try:
                    stream.close()
                except Exception:
                    pass
            closer = threading.Thread(target=_do_close, daemon=True)
            closer.start()
            closer.join(timeout=max(0.05, timeout_sec))
        self._thread.join(timeout=max(0.05, timeout_sec))
        return not self._thread.is_alive()


def _read_jsonrpc_id(proc: Any, target_id: int, deadline: float) -> dict[str, Any] | None:
    """Compat helper: uses single _JsonRpcStreamReader and always closes/joins on return."""
    reader = _JsonRpcStreamReader(proc)
    try:
        return reader.read_id(target_id, deadline)
    finally:
        reader.close(timeout_sec=0.3)


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=2.0)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:
            pass


def query_codex_home(
    codex_exe: str | None,
    codex_home: str,
    slot_id: int,
    label: str,
    is_active: bool = False,
    timeout_sec: float = 18.0,
) -> SlotStatus:
    """Query account status and rate limits for one CODEX_HOME directory."""
    auth_path = os.path.join(codex_home, "auth.json")
    if not os.path.isfile(auth_path):
        return SlotStatus(slot_id=slot_id, label=label, is_active=is_active, signed_in=False, updated_at=time.time())

    if not codex_exe or not os.path.isfile(codex_exe):
        return SlotStatus(
            slot_id=slot_id,
            label=label,
            is_active=is_active,
            signed_in=True,
            error="Не найден codex.exe",
            updated_at=time.time(),
        )

    env = os.environ.copy()
    env["CODEX_HOME"] = codex_home
    deadline = time.monotonic() + max(2.0, timeout_sec)
    proc: subprocess.Popen[str] | None = None
    reader: _JsonRpcStreamReader | None = None
    status: SlotStatus | None = None
    try:
        proc = subprocess.Popen(
            [codex_exe, "-c", 'cli_auth_credentials_store="file"', "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=CREATE_NO_WINDOW,
        )
        assert proc.stdin is not None
        reader = _JsonRpcStreamReader(proc)

        def send(obj: dict[str, Any]) -> None:
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "clientInfo": {"name": "codex-limits", "version": "1.0"},
                "capabilities": {"experimentalApi": True},
            },
        })
        init_msg = reader.read_id(1, deadline)
        if not init_msg or "error" in init_msg:
            err = "Ошибка инициализации app-server"
            if isinstance(init_msg, dict) and "error" in init_msg:
                err = classify_rpc_error(str((init_msg.get("error") or {}).get("message", "")), err)
            status = SlotStatus(
                slot_id=slot_id,
                label=label,
                is_active=is_active,
                signed_in=True,
                error=err,
                updated_at=time.time(),
            )
            return status

        send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "account/read", "params": {"refreshToken": False}})
        account_msg = reader.read_id(2, deadline)

        if isinstance(account_msg, dict) and "result" in account_msg:
            if (account_msg.get("result") or {}).get("account") is None:
                status = SlotStatus(
                    slot_id=slot_id,
                    label=label,
                    is_active=is_active,
                    signed_in=False,
                    updated_at=time.time(),
                )
                return status

        send({"jsonrpc": "2.0", "id": 3, "method": "account/rateLimits/read", "params": {}})
        limits_msg = reader.read_id(3, deadline)
        status = _parse_rpc_response(account_msg, limits_msg, slot_id, label, is_active)
        return status
    except OSError as exc:
        status = SlotStatus(
            slot_id=slot_id,
            label=label,
            is_active=is_active,
            signed_in=True,
            error=f"Ошибка запуска codex.exe ({type(exc).__name__})",
            updated_at=time.time(),
        )
        return status
    except Exception as exc:
        status = SlotStatus(
            slot_id=slot_id,
            label=label,
            is_active=is_active,
            signed_in=True,
            error=f"Ошибка опроса ({type(exc).__name__})",
            updated_at=time.time(),
        )
        return status
    finally:
        cleanup_ok = True
        if proc is not None:
            try:
                if proc.stdin is not None and hasattr(proc.stdin, "close"):
                    proc.stdin.close()
            except Exception:
                pass
            _terminate_proc(proc)
        if reader is not None:
            if not reader.close(timeout_sec=0.5):
                cleanup_ok = False
        if not cleanup_ok and status is not None and status.signed_in and not status.error:
            status.error = "Незавершённое закрытие процесса codex.exe"


class SlotStore:
    """Manages 5 isolated Codex credential slots and non-secret metadata."""

    def __init__(self, slots_root: str | None = None, codex_home: str | None = None) -> None:
        self.slots_root = slots_root or default_slots_root()
        self.codex_home = codex_home or default_codex_home()
        self.meta_path = os.path.join(self.slots_root, "slots.json")
        self.backup_auth_path = os.path.join(self.slots_root, "last_active_backup.json")
        self.tx_backup_path = os.path.join(self.slots_root, "tx_rollback_backup.json")
        self.recovery_dir = os.path.join(self.slots_root, "recovery")
        self.pending_tx_path = os.path.join(self.slots_root, "pending_switch.json")
        self.recovery_blocked = False
        self.recovery_error = ""
        self._lock = threading.RLock()
        self.data: dict[str, Any] = self._load_or_init()
        self._recover_pending_switch()

    def _default_data(self) -> dict[str, Any]:
        return {
            "version": 1,
            "active_slot": None,
            "slots": [
                {"id": i + 1, "label": DEFAULT_LABELS[i], "fingerprint": ""}
                for i in range(MAX_SLOTS)
            ],
            "ui": {
                "x_offset_from_right": DEFAULT_X_OFFSET_FROM_RIGHT,
                "y_offset_from_top": DEFAULT_Y_OFFSET_FROM_TOP,
                "refresh_interval_sec": DEFAULT_REFRESH_INTERVAL_SEC,
                "inactive_refresh_interval_sec": DEFAULT_INACTIVE_REFRESH_INTERVAL_SEC,
                "display_mode": "remaining",
                "language": DEFAULT_LANGUAGE,
            },
        }

    def _normalize_data(self, raw: Any) -> dict[str, Any]:
        base = self._default_data()
        if not isinstance(raw, dict):
            return base
        active = raw.get("active_slot")
        if isinstance(active, int) and 1 <= active <= MAX_SLOTS:
            base["active_slot"] = active
        raw_slots = raw.get("slots")
        if isinstance(raw_slots, list):
            by_id: dict[int, dict[str, Any]] = {}
            for entry in raw_slots:
                if isinstance(entry, dict) and isinstance(entry.get("id"), int):
                    sid = entry["id"]
                    if 1 <= sid <= MAX_SLOTS:
                        by_id[sid] = entry
            for slot in base["slots"]:
                sid = slot["id"]
                if sid in by_id:
                    lbl = sanitize_text(str(by_id[sid].get("label") or ""), max_len=32)
                    if lbl:
                        slot["label"] = lbl
                    fp = str(by_id[sid].get("fingerprint") or "").strip().lower()
                    if fp and _FP_HEX_RE.match(fp):
                        slot["fingerprint"] = fp
        raw_ui = raw.get("ui")
        if isinstance(raw_ui, dict):
            for key, default_val, lo, hi in (
                ("x_offset_from_right", DEFAULT_X_OFFSET_FROM_RIGHT, 0, 1200),
                ("y_offset_from_top", DEFAULT_Y_OFFSET_FROM_TOP, -4, 120),
                ("refresh_interval_sec", DEFAULT_REFRESH_INTERVAL_SEC, 30, 3600),
                ("inactive_refresh_interval_sec", DEFAULT_INACTIVE_REFRESH_INTERVAL_SEC, 60, 7200),
            ):
                val = raw_ui.get(key, default_val)
                try:
                    n = int(val)
                    base["ui"][key] = max(lo, min(hi, n))
                except Exception:
                    base["ui"][key] = default_val
            if (base["ui"]["x_offset_from_right"], base["ui"]["y_offset_from_top"]) in _LEGACY_DEFAULT_BADGE_POSITIONS:
                base["ui"]["x_offset_from_right"] = DEFAULT_X_OFFSET_FROM_RIGHT
                base["ui"]["y_offset_from_top"] = DEFAULT_Y_OFFSET_FROM_TOP
            dm = str(raw_ui.get("display_mode") or "remaining").strip().lower()
            base["ui"]["display_mode"] = dm if dm in ("remaining", "used") else "remaining"
            base["ui"]["language"] = normalize_language(str(raw_ui.get("language") or DEFAULT_LANGUAGE))
        return base

    def _load_or_init(self) -> dict[str, Any]:
        os.makedirs(self.slots_root, exist_ok=True)
        data = self._default_data()
        if os.path.isfile(self.meta_path):
            try:
                with open(self.meta_path, "r", encoding="utf-8") as f:
                    parsed = json.load(f)
                data = self._normalize_data(parsed)
            except Exception:
                # Corrupt metadata: recover safely without losing slot auth files
                data = self._default_data()
        _atomic_write_json(self.meta_path, data)
        return data

    def save(self) -> None:
        with self._lock:
            _atomic_write_json(self.meta_path, self.data)

    def slot_dir(self, slot_id: int) -> str:
        if not (1 <= slot_id <= MAX_SLOTS):
            raise ValueError(f"Invalid slot_id: {slot_id}")
        return os.path.join(self.slots_root, f"slot-{slot_id}")

    def slot_auth_path(self, slot_id: int) -> str:
        return os.path.join(self.slot_dir(slot_id), "auth.json")

    def live_auth_path(self) -> str:
        return os.path.join(self.codex_home, "auth.json")

    def has_slot_auth(self, slot_id: int) -> bool:
        return os.path.isfile(self.slot_auth_path(slot_id))

    def get_slots(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(s) for s in self.data["slots"]]

    def get_active_slot(self) -> int | None:
        with self._lock:
            return self.data.get("active_slot")

    def get_ui_config(self) -> UiConfig:
        with self._lock:
            ui = self.data["ui"]
            return UiConfig(
                x_offset_from_right=ui["x_offset_from_right"],
                y_offset_from_top=ui["y_offset_from_top"],
                refresh_interval_sec=ui["refresh_interval_sec"],
                inactive_refresh_interval_sec=ui.get(
                    "inactive_refresh_interval_sec",
                    DEFAULT_INACTIVE_REFRESH_INTERVAL_SEC,
                ),
                display_mode=ui.get("display_mode", "remaining"),
                language=normalize_language(ui.get("language", DEFAULT_LANGUAGE)),
            )

    def update_display_mode(self, mode: str) -> None:
        normalized = mode if mode in ("remaining", "used") else "remaining"
        with self._lock:
            self.data["ui"]["display_mode"] = normalized
            self.save()

    def update_language(self, language: str) -> None:
        normalized = normalize_language(language)
        with self._lock:
            self.data["ui"]["language"] = normalized
            self.save()

    def update_ui_offsets(self, x_offset_from_right: int, y_offset_from_top: int) -> None:
        with self._lock:
            self.data["ui"]["x_offset_from_right"] = max(0, min(1200, int(x_offset_from_right)))
            self.data["ui"]["y_offset_from_top"] = max(-4, min(120, int(y_offset_from_top)))
            self.save()

    def is_recovery_blocked(self) -> bool:
        return bool(self.recovery_blocked or os.path.isfile(self.pending_tx_path))

    def _cleanup_tx_files(self) -> bool:
        """Delete pending_switch.json FIRST; retain tx_rollback_backup.json if journal delete fails."""
        try:
            if os.path.isfile(self.pending_tx_path):
                os.remove(self.pending_tx_path)
        except OSError:
            self.recovery_blocked = True
            self.recovery_error = "Не удалось удалить журнал транзакции"
            return False
        try:
            if os.path.isfile(self.tx_backup_path):
                os.remove(self.tx_backup_path)
        except OSError:
            pass
        return True

    def _recover_pending_switch(self) -> None:
        """
        Recover crash-interrupted apply_slot_to_live() transaction using transaction-specific
        tx_rollback_backup.json and exact prev_sha256/target_sha256 digests.
        NEVER overwrites or deletes an unrecognized existing live auth.json.
        If recovery fails or live state is unrecognized, quarantine pending_switch.json and
        block further credential mutations (recovery_blocked=True).
        """
        if not os.path.isfile(self.pending_tx_path):
            self.recovery_blocked = False
            self.recovery_error = ""
            return
        try:
            with open(self.pending_tx_path, "r", encoding="utf-8") as f:
                tx = json.load(f)
            if not isinstance(tx, dict):
                raise ValueError("Invalid pending_switch.json")
            live_auth = self.live_auth_path()
            target_slot = tx.get("target_slot")
            prev_active = tx.get("prev_active")
            prev_valid = prev_active if (isinstance(prev_active, int) and 1 <= prev_active <= MAX_SLOTS) else None
            prev_sha = str(tx.get("prev_sha256") or "")
            target_sha = str(tx.get("target_sha256") or "")
            had_live = bool(tx.get("had_live"))
            cur_sha = _file_sha256(live_auth) if os.path.isfile(live_auth) else ""

            if isinstance(target_slot, int) and 1 <= target_slot <= MAX_SLOTS and cur_sha and cur_sha == target_sha:
                # Live auth already holds the exact target slot -> finalize metadata commit
                self.data["active_slot"] = target_slot
                self.save()
            elif had_live and prev_sha and cur_sha == prev_sha:
                # Live auth is STILL the exact previous account -> DO NOT overwrite live!
                self.data["active_slot"] = prev_valid
                self.save()
            elif had_live and not cur_sha and prev_sha and os.path.isfile(self.tx_backup_path) and _file_sha256(self.tx_backup_path) == prev_sha:
                # Live auth is MISSING (deleted mid-crash) -> safe to restore exact transaction backup
                _atomic_copy_file(self.tx_backup_path, live_auth)
                self.data["active_slot"] = prev_valid
                self.save()
            elif not had_live and not cur_sha:
                # Still no live auth as before crash
                self.data["active_slot"] = prev_valid
                self.save()
            else:
                # Unknown existing live auth (fresh login/rotation after crash) or unverifiable state:
                # NEVER overwrite or delete live! Preserve journal + backup and block mutations.
                self.recovery_blocked = True
                self.recovery_error = "Неопределённое состояние после прерванного переключения"
                return

            if not self._cleanup_tx_files():
                return
            self.recovery_blocked = False
            self.recovery_error = ""
        except Exception as exc:
            # Keep pending_switch.json and tx_rollback_backup.json intact and block mutations!
            self.recovery_blocked = True
            self.recovery_error = f"Сбой восстановления транзакции ({type(exc).__name__})"

    def _save_recovery_snapshot(self, src_path: str) -> str:
        """Preserve an unverified/rotated live auth copy in recovery/ (capped at 10 newest files)."""
        os.makedirs(self.recovery_dir, exist_ok=True)
        sha8 = _file_sha256(src_path)[:8]
        ts = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        dst = os.path.join(self.recovery_dir, f"live_{ts}_{sha8}.json")
        _atomic_copy_file(src_path, dst)
        try:
            snaps = sorted(
                (
                    os.path.join(self.recovery_dir, n)
                    for n in os.listdir(self.recovery_dir)
                    if n.startswith("live_") and n.endswith(".json")
                ),
                key=lambda p: os.path.getmtime(p),
                reverse=True,
            )
            for old in snaps[10:]:
                os.remove(old)
        except OSError:
            pass
        return dst

    def rename_slot(self, slot_id: int, new_label: str) -> bool:
        cleaned = sanitize_text(new_label or "", max_len=32)
        if not cleaned or not (1 <= slot_id <= MAX_SLOTS):
            return False
        with self._lock:
            for slot in self.data["slots"]:
                if slot["id"] == slot_id:
                    slot["label"] = cleaned
                    self.save()
                    return True
        return False

    def set_slot_fingerprint(self, slot_id: int, fingerprint: str) -> None:
        fp = (fingerprint or "").strip().lower()
        if not fp or not _FP_HEX_RE.match(fp) or not (1 <= slot_id <= MAX_SLOTS):
            return
        with self._lock:
            for slot in self.data["slots"]:
                if slot["id"] == slot_id:
                    if slot.get("fingerprint") != fp:
                        slot["fingerprint"] = fp
                        self.save()
                    return

    def clear_slot_fingerprint(self, slot_id: int) -> None:
        if not (1 <= slot_id <= MAX_SLOTS):
            return
        with self._lock:
            if self.is_recovery_blocked():
                return
            for slot in self.data["slots"]:
                if slot["id"] == slot_id and slot.get("fingerprint"):
                    slot["fingerprint"] = ""
                    self.save()
                    return

    def clear_slot(self, slot_id: int) -> bool:
        """Remove saved auth.json for a slot (never deletes live ~/.codex/auth.json)."""
        if not (1 <= slot_id <= MAX_SLOTS):
            return False
        with self._lock:
            if self.is_recovery_blocked():
                return False
            auth = self.slot_auth_path(slot_id)
            if os.path.isfile(auth):
                os.remove(auth)
            for slot in self.data["slots"]:
                if slot["id"] == slot_id:
                    slot["fingerprint"] = ""
            if self.data.get("active_slot") == slot_id:
                self.data["active_slot"] = None
            self.save()
            return True

    def import_live_auth_if_needed(self) -> int | None:
        """
        On first run (no active slot and no saved slots), import current ~/.codex/auth.json
        into slot 1 non-destructively so the user immediately sees their existing account.
        """
        with self._lock:
            if self.is_recovery_blocked():
                return None
            live = self.live_auth_path()
            if not os.path.isfile(live):
                return self.data.get("active_slot")
            if self.data.get("active_slot") is not None:
                return self.data["active_slot"]
            if any(self.has_slot_auth(i) for i in range(1, MAX_SLOTS + 1)):
                return None
            dst_dir = self.slot_dir(1)
            os.makedirs(dst_dir, exist_ok=True)
            _atomic_copy_file(live, self.slot_auth_path(1))
            self.data["active_slot"] = 1
            self.save()
            return 1

    def effective_home_for_slot(self, slot_id: int) -> str:
        """
        Query live ~/.codex for the active slot (to reuse freshly rotated tokens),
        and isolated slot-N directory for inactive slots.
        """
        with self._lock:
            if self.data.get("active_slot") == slot_id and os.path.isfile(self.live_auth_path()):
                return self.codex_home
            return self.slot_dir(slot_id)

    def sync_live_to_active_slot(self, live_fingerprint: str | None = None) -> bool:
        """
        Safely mirror live ~/.codex/auth.json back into the active slot ONLY when identity
        is positively proven:
        - Both slot expected_fp and live_fingerprint are non-empty and match, OR
        - Slot has no fingerprint yet AND slot bytes are already identical to live bytes.
        Never overwrites an existing slot on unknown, missing, or mismatched identity.
        """
        with self._lock:
            if self.is_recovery_blocked():
                return False
            active_id = self.data.get("active_slot")
            live = self.live_auth_path()
            if active_id is None or not os.path.isfile(live):
                return False
            slot_meta = next((s for s in self.data["slots"] if s["id"] == active_id), None)
            if not slot_meta:
                return False
            slot_auth = self.slot_auth_path(active_id)
            expected_fp = (slot_meta.get("fingerprint") or "").strip().lower()
            cur_fp = (live_fingerprint or "").strip().lower()
            if not cur_fp:
                return False
            if expected_fp:
                if expected_fp != cur_fp:
                    return False
                os.makedirs(self.slot_dir(active_id), exist_ok=True)
                _atomic_copy_file(live, slot_auth)
                return True
            # No stored fingerprint yet: only bind identity if bytes already match (or slot missing)
            if os.path.isfile(slot_auth):
                try:
                    if _file_sha256(slot_auth) != _file_sha256(live):
                        return False
                except Exception:
                    return False
            os.makedirs(self.slot_dir(active_id), exist_ok=True)
            _atomic_copy_file(live, slot_auth)
            slot_meta["fingerprint"] = cur_fp
            self.save()
            return True

    def apply_slot_to_live(
        self,
        target_slot_id: int,
        live_fingerprint: str | None = None,
        *,
        verified_live: bool = False,
    ) -> tuple[bool, str]:
        """
        Atomically switch ~/.codex/auth.json to target slot's auth.json.
        - Refuses to proceed if an unresolved pending_switch.json journal exists.
        - Validates target slot credential shape before modifying anything.
        - Keeps long-term recovery (last_active_backup.json / recovery/) SEPARATE from the
          per-transaction rollback snapshot (tx_rollback_backup.json).
        - Rolls back BOTH live auth and active_slot metadata from tx_rollback_backup.json on error.
        """
        if not (1 <= target_slot_id <= MAX_SLOTS):
            return False, "Неверный номер слота"
        with self._lock:
            if self.recovery_blocked or os.path.isfile(self.pending_tx_path):
                return False, self.recovery_error or "Предыдущее переключение не завершено — требуется восстановление"

            target_auth = self.slot_auth_path(target_slot_id)
            valid, val_err = validate_auth_file(target_auth)
            if not valid:
                return False, val_err

            live_auth = self.live_auth_path()
            had_live = os.path.isfile(live_auth)
            prev_active = self.data.get("active_slot")
            prev_sha = ""

            if verified_live and prev_active is not None and had_live and prev_active != target_slot_id:
                try:
                    self.sync_live_to_active_slot(live_fingerprint=live_fingerprint)
                except Exception:
                    pass

            if had_live:
                try:
                    prev_sha = _file_sha256(live_auth)
                    # 1. Always capture exact outgoing live snapshot for THIS transaction's rollback
                    _atomic_copy_file(live_auth, self.tx_backup_path)
                    # 2. Separately preserve diverged/rotated live copy in long-term recovery storage
                    prev_slot_auth = self.slot_auth_path(prev_active) if (prev_active is not None) else ""
                    matches_prev_slot = False
                    if prev_slot_auth and os.path.isfile(prev_slot_auth):
                        try:
                            matches_prev_slot = (_file_sha256(prev_slot_auth) == prev_sha)
                        except Exception:
                            matches_prev_slot = False
                    if not matches_prev_slot or not os.path.isfile(self.backup_auth_path):
                        _atomic_copy_file(live_auth, self.backup_auth_path)
                        if not matches_prev_slot:
                            self._save_recovery_snapshot(live_auth)
                except Exception as exc:
                    return False, f"Не удалось сделать резервную копию ({type(exc).__name__})"

            target_sha = _file_sha256(target_auth)
            tx_payload = {
                "prev_active": prev_active,
                "target_slot": target_slot_id,
                "had_live": had_live,
                "prev_sha256": prev_sha,
                "target_sha256": target_sha,
                "ts": time.time(),
            }
            try:
                _atomic_write_json(self.pending_tx_path, tx_payload)
            except Exception as exc:
                return False, f"Ошибка записи журнала транзакции ({type(exc).__name__})"

            live_replaced = False
            try:
                os.makedirs(self.codex_home, exist_ok=True)
                _atomic_copy_file(target_auth, live_auth)
                live_replaced = True
                self.data["active_slot"] = target_slot_id
                self.save()
                if not self._cleanup_tx_files():
                    return False, "Переключение применено, но очистка журнала не завершена — требуется восстановление"
                return True, ""
            except Exception as exc:
                self.data["active_slot"] = prev_active
                rollback_err = ""
                if live_replaced:
                    try:
                        if had_live:
                            _atomic_copy_file(self.tx_backup_path, live_auth)
                        elif os.path.exists(live_auth):
                            os.remove(live_auth)
                        if not self._cleanup_tx_files():
                            rollback_err = f"; {self.recovery_error}"
                    except Exception as rb_exc:
                        self.recovery_blocked = True
                        self.recovery_error = f"Ошибка отката ({type(rb_exc).__name__})"
                        rollback_err = f"; {self.recovery_error}"
                else:
                    if not self._cleanup_tx_files():
                        rollback_err = f"; {self.recovery_error}"
                return False, f"Ошибка переключения ({type(exc).__name__}){rollback_err}"

    def mark_duplicates(self, statuses: list[SlotStatus]) -> None:
        seen: dict[str, int] = {}
        for s in statuses:
            s.duplicate_of = None
            if s.signed_in and s.account_fingerprint:
                if s.account_fingerprint in seen:
                    s.duplicate_of = seen[s.account_fingerprint]
                else:
                    seen[s.account_fingerprint] = s.slot_id
