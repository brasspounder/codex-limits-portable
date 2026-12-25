# Codex Limits (Windows Portable & Python)

English | [Русский](README_RU.md)

A lightweight launcher and floating rate-limit overlay for the official **OpenAI Codex Desktop** (`OpenAI.Codex` MSIX / `ChatGPT.exe`) app on Windows 10/11 (x64), with **up to 5 account slots**, **1-click account switching**, **full exit on `X`**, and **EN / RU UI**.

Available in two forms:
1. **Windows Portable (`.zip`)** — installer-free PyInstaller `--onedir --windowed` bundle (`CodexFullExit.exe`), no Python or Qt required.
2. **Pure Python (`codex-limits/` + `codex-launcher/`)** — lightweight source install.

![Codex Limits overlay attached to OpenAI Codex Desktop](assets/screenshot.jpg)

## Features

- **Attached Titlebar Pill Badge**: Docks cleanly next to Codex's minimize button, tracks DWM extended frame bounds & per-monitor DPI scaling, and automatically hides when Codex is minimized, hidden, closed, or covered by another window.
- **Up to 5 Account Slots**:
  - Automatically imports the current `%USERPROFILE%\.codex\auth.json` into **Slot 1** (`Codex (main)`) on first run without deleting the original.
  - Add additional accounts via browser login (`codex.exe -c cli_auth_credentials_store="file" login`).
  - Switch between accounts in 1 click with atomic backup/rollback and `switch.lock` coordination.
  - Rename slots, re-authenticate, or clear inactive slots via each card's `⋯` menu.
- **Settings Menu (`⋯` between `↻` and `×`)**:
  - Toggle **Remaining %** / **Used %**.
  - Switch UI language live between **English (EN)** *(default)* and **Russian (RU)** (persisted in `slots.json`).
- **Full Exit on Close (`X`)**:
  - Launches `ChatGPT.exe` together with the overlay and shuts down both Codex Desktop and its helper processes cleanly when the window is closed (protects standalone `codex exec` CLI invocations and their descendants).
- **True Portable Mode (No Installer, No Registry, No Autostart)**:
  - Everything lives inside the `data\` folder next to `CodexFullExit.exe` (when `data\` or a `portable` marker file is present).
  - Automatically creates/updates the `Codex (Full Exit)` Desktop shortcut on first launch or after moving the folder (never overwrites an unrelated same-name shortcut, and respects manual deletion while the path is unchanged).
  - Uninstall = close Codex → delete the Desktop shortcut → delete the folder.

## Requirements

- Windows 10 or Windows 11 (64-bit)
- Installed **OpenAI.Codex** Desktop app (Microsoft Store / MSIX)
- **No Python or Qt required** for the prebuilt portable package

## Quick Start (Portable Package)

1. Download `CodexLimits-Portable.zip` from [Releases](https://github.com/brasspounder/codex-limits-portable/releases).
2. Extract the **`CodexLimits-Portable`** folder to a user-writable directory (for example `C:\Apps\CodexLimits-Portable\`). Avoid `Program Files`.
3. Double-click **`CodexFullExit.exe`**.
   - On first run, a `Codex (Full Exit)` shortcut is created on your Desktop using the embedded icon.
   - Your existing `%USERPROFILE%\.codex\auth.json` is copied into `data\slot-1\`.
4. Use the **`Codex (Full Exit)`** shortcut going forward.

### Controls

- **Left-click badge** — toggle the limits panel
- **`Shift` + drag badge** — reposition along the titlebar (saved automatically)
- **Right-click badge** — open/hide panel, refresh limits, reset position, exit widget
- **`↻`** — refresh all slots now (auto-refresh defaults: `15 min` active / `30 min` inactive)
- **`⋯` (panel header)** — switch `Remaining % / Used %` and `English (EN) / Русский (RU)`

### CLI Flags

```text
CodexFullExit.exe --create-shortcut   Create or refresh the Desktop shortcut and exit
CodexFullExit.exe --no-shortcut       Skip automatic Desktop shortcut creation
CodexFullExit.exe --no-limits         Launch Codex without the floating limits overlay
CodexFullExit.exe --allow-tray        Do not kill background Codex helpers when closing (X)
CodexFullExit.exe --standalone        Run only the limits overlay (wait for Codex window)
CodexFullExit.exe --print-paths       Print resolved portable paths as JSON and exit
CodexFullExit.exe --smoke-test        Instantiate the UI offscreen and exit
```

## Quick Start (Run from Python Source)

Prerequisites: Windows 10/11 (x64), Python 3.12+ (`python` in `PATH`), installed **OpenAI.Codex** Desktop app.

```powershell
git clone https://github.com/brasspounder/codex-limits-portable.git
cd codex-limits-portable

python -m venv .venv
.venv\Scripts\python -m pip install PySide6

# Launch Codex + floating limits overlay (full exit on X)
.venv\Scripts\pythonw codex-launcher\start_codex.pyw

# Or launch only the floating limits overlay (stores slots in %USERPROFILE%\.codex-slots\)
.venv\Scripts\pythonw codex-limits\codex_limits.pyw
```

## Storage & Privacy

While the `data\` folder exists next to `CodexFullExit.exe`, all state is stored strictly inside it:

| File / Folder | Contents |
| :--- | :--- |
| `data\slots.json` | Slot labels, active slot ID, badge offsets, display mode, language, and short SHA-256 fingerprints *(no tokens or emails)* |
| `data\slot-1\` .. `data\slot-5\` | Isolated `CODEX_HOME` directories containing `auth.json` |
| `data\last_active_backup.json` | Recovery snapshot of the previous active login |
| `data\switch.lock` | Ownership-checked lock coordinating account switches with the launcher |
| `data\shortcut_state.json` | Last target path used for Desktop shortcut management |
| `data\limits.log`, `data\launcher.log` | Sanitized operational logs (emails, JWTs, API keys, and auth headers are redacted) |

> **Security warning:** After signing in to your accounts, **do not share your folder with `data\` inside** — `data\slot-*\auth.json` contains OAuth tokens. The only file outside the portable folder is OpenAI Codex's own `%USERPROFILE%\.codex\auth.json` (never deleted on uninstall).

### Hybrid Fallback Mode

If you delete `data\` (and there is no `portable` marker file), the app falls back to storing slots in `%USERPROFILE%\.codex-slots\` (logs next to the executable). Uninstalling the folder does **not** remove `%USERPROFILE%\.codex-slots\` in fallback mode. If `data` exists as a non-directory or symlink/junction, the app fails closed instead of silently switching storage modes.

## Building from Source

Prerequisites: Python 3.12+ (`python` in `PATH`), `PySide6`, `PyInstaller`.

```powershell
# Build clean portable bundle -> windows-version\dist\CodexLimits-Portable\
powershell -NoProfile -ExecutionPolicy Bypass -File .\windows-version\build_portable.ps1

# Run verification suites
powershell -NoProfile -ExecutionPolicy Bypass -File .\codex-launcher\scripts\check.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\codex-limits\scripts\check.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\windows-version\scripts\check.ps1 -RequireExe
```

`build_portable.ps1` uses isolated staging directories, checks physical path boundaries and NTFS reparse points, refuses to overwrite an existing bundle with non-empty `data\`, and swaps in the new build only after validation succeeds.

## Repository Layout

- `windows-version/` — unified portable Windows entrypoint (`app_entry.py`), hardened PyInstaller builder (`build_portable.ps1`), end-user README, tests, and `check.ps1`
- `codex-limits/` — PySide6 floating overlay (`codex_limits.pyw`), atomic 5-slot backend (`codex_limits_core.py`), Win32 window tracker (`window_tracker.py`), tests, and `check.ps1`
- `codex-launcher/` — `OpenAI.Codex` launcher with full exit on `X` and `codex exec` protection (`start_codex.pyw`), cached app icon (`codex-clean-s.ico`), tests, and `check.ps1`
- `assets/screenshot.jpg` — UI screenshot

## Notes

- Standard OpenAI Codex only stores a single active login (`%USERPROFILE%\.codex\auth.json`); Slot 1 imports that active session automatically, and Slots 2–5 are added via `Sign in`.
- Because the package is built with PyInstaller (`--onedir --windowed`), Windows Defender / SmartScreen may prompt on first run if unsigned.
