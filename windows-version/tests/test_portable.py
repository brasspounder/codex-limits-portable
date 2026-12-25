# -*- coding: utf-8 -*-
"""Isolated unit and negative tests for windows-version portable entrypoint."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

WIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WIN_DIR not in sys.path:
    sys.path.insert(0, WIN_DIR)

import app_entry  # noqa: E402


class TestPortablePaths(unittest.TestCase):
    def test_hybrid_uses_data_dir_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)
            fallback = os.path.join(tmp, "fallback-slots")
            resolved, is_portable = app_entry.resolve_data_dir(tmp, fallback_dir=fallback)
            self.assertTrue(is_portable)
            self.assertEqual(os.path.abspath(resolved), os.path.abspath(data_dir))
            paths = app_entry.resolve_paths(app_dir=tmp, fallback_dir=fallback)
            self.assertTrue(paths["is_portable"])
            self.assertEqual(paths["limits_log"], os.path.join(data_dir, "limits.log"))
            self.assertEqual(paths["launcher_log"], os.path.join(data_dir, "launcher.log"))
            self.assertEqual(paths["switch_lock"], os.path.join(data_dir, "switch.lock"))
            self.assertEqual(paths["shortcut_state"], os.path.join(data_dir, "shortcut_state.json"))

    def test_hybrid_creates_data_dir_for_portable_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            marker = os.path.join(tmp, "portable")
            with open(marker, "w", encoding="utf-8") as f:
                f.write("")
            fallback = os.path.join(tmp, "fallback-slots")
            resolved, is_portable = app_entry.resolve_data_dir(tmp, fallback_dir=fallback)
            self.assertTrue(is_portable)
            self.assertTrue(os.path.isdir(resolved))
            self.assertEqual(os.path.abspath(resolved), os.path.abspath(os.path.join(tmp, "data")))

    def test_hybrid_falls_back_without_marker_or_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fallback = os.path.join(tmp, "fallback-slots")
            paths = app_entry.resolve_paths(app_dir=tmp, fallback_dir=fallback)
            self.assertFalse(paths["is_portable"])
            self.assertEqual(paths["data_dir"], fallback)
            # Non-portable frozen logs must live next to app_dir, not inside data_dir or _internal
            self.assertEqual(paths["limits_log"], os.path.join(tmp, "limits.log"))
            self.assertEqual(paths["launcher_log"], os.path.join(tmp, "launcher.log"))
            self.assertEqual(paths["switch_lock"], os.path.join(fallback, "switch.lock"))

    def test_get_app_dir_frozen_vs_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = os.path.join(tmp, "CodexFullExit.exe")
            fake_py = os.path.join(tmp, "sub", "app_entry.py")
            self.assertEqual(app_entry.get_app_dir(executable=fake_exe, frozen=True), os.path.abspath(tmp))
            self.assertEqual(
                app_entry.get_app_dir(file_path=fake_py, frozen=False),
                os.path.abspath(os.path.join(tmp, "sub")),
            )

    def test_build_overlay_command(self) -> None:
        frozen_cmd = app_entry.build_overlay_command(extra_args=["--standalone"], frozen=True)
        self.assertEqual(frozen_cmd, [sys.executable, "--overlay", "--standalone"])
        src_cmd = app_entry.build_overlay_command(extra_args=["--smoke-test"], frozen=False)
        self.assertEqual(src_cmd[0], sys.executable)
        self.assertEqual(src_cmd[2:], ["--overlay", "--smoke-test"])


class TestCoreAndLauncherPatching(unittest.TestCase):
    def test_core_paths_redirect_slots_and_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)
            paths = app_entry.resolve_paths(app_dir=tmp)
            core = app_entry.load_core_module()
            orig_slots = core.default_slots_root
            orig_log = core.log_event
            try:
                patched_log = app_entry.configure_core_paths(core, paths)
                self.assertEqual(core.default_slots_root(), data_dir)
                self.assertTrue(patched_log("hello portable alice@example.com"))
                self.assertTrue(os.path.isfile(paths["limits_log"]))
                with open(paths["limits_log"], "r", encoding="utf-8") as f:
                    content = f.read()
                self.assertIn("hello portable", content)
                self.assertNotIn("alice@example.com", content)
                # Explicit log_path must still be honored
                explicit = os.path.join(tmp, "custom.log")
                self.assertTrue(patched_log("explicit line", log_path=explicit))
                self.assertTrue(os.path.isfile(explicit))
            finally:
                core.default_slots_root = orig_slots
                core.log_event = orig_log

    def test_launcher_switch_lock_uses_portable_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)
            paths = app_entry.resolve_paths(app_dir=tmp)
            launcher = app_entry.load_launcher_module()
            orig_log = launcher.LOG_FILE
            orig_lock = launcher.SLOTS_SWITCH_LOCK
            orig_switch = launcher.is_switch_in_progress
            orig_start = launcher.start_limits_overlay
            try:
                app_entry.configure_launcher_paths(launcher, paths, overlay_cmd=[sys.executable, "-c", "pass"])
                self.assertEqual(launcher.LOG_FILE, paths["launcher_log"])
                self.assertEqual(launcher.SLOTS_SWITCH_LOCK, paths["switch_lock"])
                self.assertFalse(launcher.is_switch_in_progress())
                with open(paths["switch_lock"], "w", encoding="utf-8") as f:
                    json.dump({"ts": 9999999999.0, "owner": "test"}, f)
                self.assertTrue(launcher.is_switch_in_progress())
                launcher.log("portable launcher test")
                self.assertTrue(os.path.isfile(paths["launcher_log"]))
            finally:
                launcher.LOG_FILE = orig_log
                launcher.SLOTS_SWITCH_LOCK = orig_lock
                launcher.is_switch_in_progress = orig_switch
                launcher.start_limits_overlay = orig_start

    def test_overlay_module_receives_patched_log_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)
            paths = app_entry.resolve_paths(app_dir=tmp)
            core = app_entry.load_core_module()
            orig_slots = core.default_slots_root
            orig_log = core.log_event
            sys.modules.pop("codex_limits_app", None)
            try:
                patched_log = app_entry.configure_core_paths(core, paths)
                overlay = app_entry.load_overlay_module()
                self.assertIs(overlay.log_event, patched_log)
            finally:
                core.default_slots_root = orig_slots
                core.log_event = orig_log
                sys.modules.pop("codex_limits_app", None)


class TestShortcutLifecycle(unittest.TestCase):
    def _inspect_shortcut(self, lnk_path: str) -> dict[str, str]:
        env = os.environ.copy()
        env["CODEX_TEST_LNK"] = lnk_path
        ps = (
            "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
            "$ws = New-Object -ComObject WScript.Shell; "
            "$sc = $ws.CreateShortcut($env:CODEX_TEST_LNK); "
            "[pscustomobject]@{ TargetPath=$sc.TargetPath; WorkingDirectory=$sc.WorkingDirectory; "
            "IconLocation=$sc.IconLocation; Description=$sc.Description; Arguments=$sc.Arguments } | "
            "ConvertTo-Json -Compress"
        )
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps],
            env=env,
            creationflags=app_entry.CREATE_NO_WINDOW,
            timeout=15,
        ).decode("utf-8", errors="strict")
        return json.loads(out)

    def test_create_respect_delete_and_move_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            desktop = os.path.join(tmp, "Рабочий стол 'test'")
            app1 = os.path.join(tmp, "Папка 1's")
            app2 = os.path.join(tmp, "Папка 2's")
            os.makedirs(desktop)
            os.makedirs(app1)
            os.makedirs(app2)

            exe1 = os.path.join(app1, "CodexFullExit.exe")
            exe2 = os.path.join(app2, "CodexFullExit.exe")
            with open(exe1, "wb") as f:
                f.write(b"MZ")
            shutil.copy2(exe1, exe2)

            state_path = os.path.join(app1, "data", "shortcut_state.json")

            # 1) First run creates shortcut + state
            created, lnk = app_entry.ensure_desktop_shortcut(exe1, app1, state_path, desktop_dir=desktop)
            self.assertTrue(created)
            self.assertIsNotNone(lnk)
            assert lnk is not None
            self.assertTrue(os.path.isfile(lnk))
            info = self._inspect_shortcut(lnk)
            self.assertEqual(os.path.normcase(os.path.realpath(info["TargetPath"])), os.path.normcase(os.path.realpath(exe1)))
            self.assertEqual(os.path.normcase(os.path.realpath(info["WorkingDirectory"])), os.path.normcase(os.path.realpath(app1)))
            self.assertTrue(info["IconLocation"].endswith(",0"))
            self.assertEqual(info["Arguments"], "")

            # 2) User deletes shortcut intentionally -> next run with same exe path does NOT recreate
            os.remove(lnk)
            created2, _ = app_entry.ensure_desktop_shortcut(exe1, app1, state_path, desktop_dir=desktop)
            self.assertFalse(created2)
            self.assertFalse(os.path.exists(lnk))

            # 3) Folder moved -> target path changed -> shortcut auto-updates to new path
            created3, lnk3 = app_entry.ensure_desktop_shortcut(exe2, app2, state_path, desktop_dir=desktop)
            self.assertTrue(created3)
            self.assertIsNotNone(lnk3)
            assert lnk3 is not None
            self.assertTrue(os.path.isfile(lnk3))
            info3 = self._inspect_shortcut(lnk3)
            self.assertEqual(os.path.normcase(os.path.realpath(info3["TargetPath"])), os.path.normcase(os.path.realpath(exe2)))
            self.assertEqual(os.path.normcase(os.path.realpath(info3["WorkingDirectory"])), os.path.normcase(os.path.realpath(app2)))

    def test_corrupted_state_json_recovers_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "CodexFullExit.exe")
            with open(exe, "wb") as f:
                f.write(b"MZ")
            state_path = os.path.join(tmp, "shortcut_state.json")
            with open(state_path, "w", encoding="utf-8") as f:
                f.write("{broken json")

            calls: list[str] = []

            def fake_creator(target_exe: str, working_dir: str, desktop_dir: str | None = None) -> str:
                calls.append(target_exe)
                return os.path.join(tmp, "Codex (Full Exit).lnk")

            created, lnk = app_entry.ensure_desktop_shortcut(
                exe, tmp, state_path, desktop_dir=tmp, creator=fake_creator
            )
            self.assertTrue(created)
            self.assertEqual(len(calls), 1)
            self.assertTrue(lnk)
            with open(state_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["target"], os.path.abspath(exe))

    def test_negative_missing_target_or_desktop_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_exe = os.path.join(tmp, "nope.exe")
            missing_desk = os.path.join(tmp, "no-desktop")
            self.assertIsNone(app_entry.create_desktop_shortcut(missing_exe, tmp, desktop_dir=tmp))
            real_exe = os.path.join(tmp, "real.exe")
            with open(real_exe, "wb") as f:
                f.write(b"MZ")
            self.assertIsNone(app_entry.create_desktop_shortcut(real_exe, tmp, desktop_dir=missing_desk))
            created, lnk = app_entry.ensure_desktop_shortcut(
                real_exe, tmp, os.path.join(tmp, "state.json"), desktop_dir=missing_desk
            )
            self.assertFalse(created)
            self.assertIsNone(lnk)
            self.assertFalse(os.path.exists(os.path.join(tmp, "state.json")))

    def test_launcher_lazy_import_does_not_load_pyside6(self) -> None:
        # Spawn clean Python subprocess that runs --print-paths and checks PySide6 wasn't imported
        code = (
            "import sys; sys.path.insert(0, r'" + WIN_DIR.replace("'", "\\'") + "'); "
            "import app_entry; app_entry.load_launcher_module(); "
            "assert 'PySide6' not in sys.modules, 'PySide6 leaked into launcher'; "
            "print('LAZY_OK')"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("LAZY_OK", res.stdout)


class TestDotRound1Regressions(unittest.TestCase):
    def test_wrong_type_data_or_marker_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_data = os.path.join(tmp, "data")
            with open(bad_data, "w", encoding="utf-8") as f:
                f.write("not a directory")
            with self.assertRaises(RuntimeError):
                app_entry.resolve_data_dir(tmp, fallback_dir=os.path.join(tmp, "fb"))

        with tempfile.TemporaryDirectory() as tmp:
            bad_marker = os.path.join(tmp, "portable")
            os.makedirs(bad_marker)
            with self.assertRaises(RuntimeError):
                app_entry.resolve_data_dir(tmp, fallback_dir=os.path.join(tmp, "fb"))

    def test_reparse_point_data_dir_rejected(self) -> None:
        import types
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)
            real_lstat = os.lstat

            def fake_lstat(path: str):
                st = real_lstat(path)
                if os.path.abspath(path) == os.path.abspath(data_dir):
                    return types.SimpleNamespace(
                        st_mode=st.st_mode,
                        st_file_attributes=getattr(st, "st_file_attributes", 0) | app_entry._FILE_ATTRIBUTE_REPARSE_POINT,
                    )
                return st

            with mock.patch.object(app_entry.os, "lstat", side_effect=fake_lstat):
                with self.assertRaises(RuntimeError):
                    app_entry.resolve_data_dir(tmp, fallback_dir=os.path.join(tmp, "fb"))

    def test_fsync_failure_not_reported_as_success_and_preserves_old_state(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "shortcut_state.json")
            original = {"target": r"C:\old\CodexFullExit.exe", "shortcut_path": r"C:\desk\Codex (Full Exit).lnk"}
            app_entry._atomic_write_json(state_path, original)
            with open(state_path, "rb") as f:
                before = f.read()

            with mock.patch.object(app_entry.os, "fsync", side_effect=OSError("fsync failed")):
                with self.assertRaises(OSError):
                    app_entry._atomic_write_json(state_path, {"target": "new"})

            with open(state_path, "rb") as f:
                self.assertEqual(f.read(), before)
            # No leaked temporary files
            self.assertEqual(os.listdir(tmp), ["shortcut_state.json"])

            exe = os.path.join(tmp, "CodexFullExit.exe")
            with open(exe, "wb") as f:
                f.write(b"MZ")
            desk = os.path.join(tmp, "Desktop")
            os.makedirs(desk)
            with mock.patch.object(app_entry.os, "fsync", side_effect=OSError("disk error")):
                res = app_entry.ensure_desktop_shortcut_detailed(
                    exe,
                    tmp,
                    state_path,
                    desktop_dir=desk,
                    force=True,
                    creator=lambda target_exe, working_dir, desktop_dir=None: os.path.join(desk, app_entry.APP_SHORTCUT_NAME),
                )
            self.assertTrue(res["created"])
            self.assertFalse(res["state_saved"])
            self.assertEqual(res["reason"], "state_save_failed")

    def test_unowned_existing_shortcut_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            desk = os.path.join(tmp, "Desktop")
            os.makedirs(desk)
            exe = os.path.join(tmp, "CodexFullExit.exe")
            with open(exe, "wb") as f:
                f.write(b"MZ")
            lnk = os.path.join(desk, app_entry.APP_SHORTCUT_NAME)
            with open(lnk, "wb") as f:
                f.write(b"USER_CUSTOM_SHORTCUT")
            state_path = os.path.join(tmp, "data", "shortcut_state.json")

            called = []

            def fake_creator(target_exe: str, working_dir: str, desktop_dir: str | None = None) -> str:
                called.append(target_exe)
                return lnk

            res = app_entry.ensure_desktop_shortcut_detailed(
                exe,
                tmp,
                state_path,
                desktop_dir=desk,
                force=False,
                creator=fake_creator,
                inspector=lambda _p: {
                    "TargetPath": r"C:\OtherApp\other.exe",
                    "WorkingDirectory": r"C:\OtherApp",
                    "IconLocation": "",
                    "Description": "Unrelated user shortcut",
                    "Arguments": "",
                },
            )
            self.assertFalse(res["created"])
            self.assertEqual(res["reason"], "existing_shortcut_unowned")
            self.assertEqual(called, [])
            with open(lnk, "rb") as f:
                self.assertEqual(f.read(), b"USER_CUSTOM_SHORTCUT")
            self.assertFalse(os.path.exists(state_path))

    def test_build_script_preserves_existing_dist_and_checks_boundaries(self) -> None:
        build_ps = os.path.join(WIN_DIR, "build_portable.ps1")
        with open(build_ps, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("Assert-SafeBoundaryDir", src)
        self.assertIn("Move-Item -LiteralPath $portableDir -Destination $backupDir", src)
        self.assertIn("data\\.", src)
        # Ensure unconditional pre-build deletion of $portableDir does not exist
        self.assertNotIn("Remove-Item -LiteralPath $portableDir -Recurse -Force", src)

    def test_build_script_refuses_nonempty_data_in_isolated_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            win_copy = os.path.join(tmp, "windows-version")
            limits_copy = os.path.join(tmp, "codex-limits")
            launcher_copy = os.path.join(tmp, "codex-launcher")
            os.makedirs(win_copy)
            os.makedirs(limits_copy)
            os.makedirs(launcher_copy)
            shutil.copy2(os.path.join(WIN_DIR, "build_portable.ps1"), os.path.join(win_copy, "build_portable.ps1"))
            for p in (
                os.path.join(win_copy, "app_entry.py"),
                os.path.join(win_copy, "PORTABLE_README.txt"),
                os.path.join(win_copy, "PORTABLE_README_EN.txt"),
                os.path.join(limits_copy, "codex_limits_core.py"),
                os.path.join(limits_copy, "window_tracker.py"),
                os.path.join(limits_copy, "codex_limits.pyw"),
                os.path.join(launcher_copy, "start_codex.pyw"),
                os.path.join(launcher_copy, "codex-clean-s.ico"),
            ):
                with open(p, "wb") as f:
                    f.write(b"x")
            data_dir = os.path.join(win_copy, "dist", "CodexLimits-Portable", "data")
            os.makedirs(data_dir)
            sentinel = os.path.join(data_dir, "keep_me.json")
            with open(sentinel, "w", encoding="utf-8") as f:
                f.write('{"keep":true}')

            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(win_copy, "build_portable.ps1")],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(os.path.isfile(sentinel))

    def test_unavailable_path_metadata_fails_closed(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "data")
            real_lstat = os.lstat

            def fail_lstat(path: str):
                if os.path.abspath(path) == os.path.abspath(target):
                    raise PermissionError("access denied")
                return real_lstat(path)

            with mock.patch.object(app_entry.os, "lstat", side_effect=fail_lstat):
                with self.assertRaises(RuntimeError):
                    app_entry.resolve_data_dir(tmp, fallback_dir=os.path.join(tmp, "fb"))

    def test_ownership_rejects_description_only_match(self) -> None:
        info = {
            "TargetPath": r"C:\OtherApp\unrelated.exe",
            "WorkingDirectory": r"C:\OtherApp",
            "IconLocation": "",
            "Description": app_entry.SHORTCUT_DESCRIPTION,
            "Arguments": "",
        }
        self.assertFalse(app_entry.is_owned_shortcut(info, r"C:\App\CodexFullExit.exe"))
        self.assertFalse(app_entry.is_owned_shortcut({"Description": app_entry.SHORTCUT_DESCRIPTION}, r"C:\App\CodexFullExit.exe"))
        self.assertTrue(
            app_entry.is_owned_shortcut(
                {"TargetPath": r"C:\App\CodexFullExit.exe", "Description": "anything"},
                r"C:\App\CodexFullExit.exe",
            )
        )
        self.assertTrue(
            app_entry.is_owned_shortcut(
                {"TargetPath": r"C:\Old\CodexFullExit.exe", "Description": ""},
                r"C:\New\CodexFullExit.exe",
                previous_target=r"C:\Old\CodexFullExit.exe",
            )
        )

    def test_build_script_revalidates_before_commit_and_checks_tree(self) -> None:
        build_ps = os.path.join(WIN_DIR, "build_portable.ps1")
        with open(build_ps, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("Assert-NoReparseInAncestors", src)
        self.assertIn("Assert-NoReparseInTree", src)
        self.assertIn("Remove-VerifiedTempDir", src)
        # Must call Assert-PortableDataSafeToReplace at least 3 times (pre-build, pre-commit, post-swap backup check)
        self.assertGreaterEqual(src.count("Assert-PortableDataSafeToReplace -Root"), 3)


if __name__ == "__main__":
    unittest.main()
