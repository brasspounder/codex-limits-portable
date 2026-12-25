Codex (Full Exit + Limits Overlay) — Portable for Windows 10/11 (x64)
====================================================================

Requirements
------------
- Windows 10 or Windows 11 (64-bit)
- Installed OpenAI.Codex Desktop app (Microsoft Store / MSIX)
- Python and Qt are NOT required

How to Run
----------
1. Extract this folder to a user-writable directory
   (for example: C:\Apps\CodexLimits-Portable\). Do NOT place it in Program Files.
2. Double-click CodexFullExit.exe.
3. On first launch (and whenever you move the folder to a new path), a Desktop
   shortcut named "Codex (Full Exit)" is created automatically — unless an
   unrelated shortcut with the same name already exists.
4. Going forward, launch Codex via that shortcut. A floating rate-limit pill
   badge attaches to the top-right titlebar of the Codex window.
   Closing Codex with (X) exits both Codex and the overlay cleanly.

Where Data Is Stored (Portable Mode)
------------------------------------
A data\ folder sits next to CodexFullExit.exe. While it exists, everything is
stored strictly inside it:
- slots.json              — slot labels, active slot, badge offsets, mode, language
- slot-1\ .. slot-5\      — isolated account credential directories (auth.json)
- last_active_backup.json — recovery backup of the previous active login
- switch.lock             — lock coordinating account switching with the launcher
- shortcut_state.json     — last target path for Desktop shortcut management
- limits.log, launcher.log — sanitized operational logs

IMPORTANT: After signing in to your accounts, do NOT share this folder with
data\ inside — data\slot-*\auth.json contains OAuth tokens!
(The only file outside this folder is OpenAI Codex's own %USERPROFILE%\.codex\auth.json.)

If you delete data\ (and there is no "portable" marker file), the app switches
to fallback mode and stores slots in %USERPROFILE%\.codex-slots\ (logs next to .exe).

If "data" exists as a regular file or symlink/junction, the app stops with an
error instead of silently switching storage modes.

Useful CLI Flags
----------------
- CodexFullExit.exe --create-shortcut   — create or refresh the Desktop shortcut
- CodexFullExit.exe --no-shortcut       — skip automatic Desktop shortcut creation
- CodexFullExit.exe --no-limits         — launch Codex without the limits overlay
- CodexFullExit.exe --allow-tray        — do not exit Codex helpers on close (X)
- CodexFullExit.exe --standalone        — run only the overlay (wait for Codex)

How to Uninstall Completely
---------------------------
1. Close Codex (and the overlay, if running standalone).
2. Delete the "Codex (Full Exit)" shortcut from your Desktop.
3. Delete this folder.

Note: If you ran in fallback mode (without data\), deleting this folder does NOT
delete %USERPROFILE%\.codex-slots\ or its backups. OpenAI Codex's own
%USERPROFILE%\.codex\auth.json is never deleted automatically.

No registry entries, Windows services, or autostart items are created.
