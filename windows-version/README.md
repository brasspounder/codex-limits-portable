# Portable Windows Version (`windows-version/`)

Builds a standalone, installer-free Windows x64 portable package unifying:
- [`codex-launcher/start_codex.pyw`](../codex-launcher/start_codex.pyw) (launches `OpenAI.Codex`, shuts down Codex + helpers cleanly on `X`)
- [`codex-limits/codex_limits.pyw`](../codex-limits/codex_limits.pyw) (PySide6 floating titlebar badge & 5-slot switcher)

The live Python scripts in `codex-limits/` and `codex-launcher/` are **never modified**; `build_portable.ps1` stages copies into a temporary `build_src/` directory and builds a single PyInstaller `--onedir --windowed` executable (`CodexFullExit.exe`).

## Portable Layout (`dist/CodexLimits-Portable/`)
- `CodexFullExit.exe` — default launcher mode; `--overlay` runs the Qt overlay (lazy-imported only in overlay mode).
- `_internal/` — bundled Python 3.14 + minimal PySide6 runtime (`QtCore`/`QtGui`/`QtWidgets`).
- `data/` — created empty during build so portable mode is active out of the box.
- `README.txt` — Russian end-user instructions.

Uninstall = close Codex/overlay, delete Desktop shortcut `Codex (Full Exit).lnk`, and delete the folder. No registry entries, services, or autostart entries are created.

## Hybrid Storage Rule
- If `<exe_dir>\data\` exists OR `<exe_dir>\portable` marker file exists: all slots (`slots.json`, `slot-1..5\`), `last_active_backup.json`, `switch.lock`, `shortcut_state.json`, `limits.log`, and `launcher.log` stay inside `<exe_dir>\data\`.
- Otherwise falls back to `%USERPROFILE%\.codex-slots\` (logs next to the executable).

## Automatic Desktop Shortcut
- On first launch in frozen mode (or after moving the folder to a new path), `CodexFullExit.exe` creates/updates `Desktop\Codex (Full Exit).lnk` pointing to itself with its embedded `codex-clean-s.ico` icon.
- `data\shortcut_state.json` records the last target path so an intentionally deleted shortcut is not recreated on every launch.
- CLI helpers: `--create-shortcut`, `--no-shortcut`, `--standalone`, `--no-limits`, `--allow-tray`, `--print-paths`, `--smoke-test`.

## Build & Verify
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_portable.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\check.ps1 -RequireExe
```
