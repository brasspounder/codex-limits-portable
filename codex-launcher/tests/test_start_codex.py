# -*- coding: utf-8 -*-
"""Isolated unit, negative, and disposable-process Win32 tests for start_codex.pyw."""

import ctypes
import ctypes.wintypes
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "start_codex.pyw"
_SPEC = importlib.util.spec_from_file_location("start_codex", SCRIPT)
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)

DESKTOP_EXE = r"C:\Program Files\WindowsApps\OpenAI.Codex_26.1218.5643.0_x64__2p2nqsd0c76g0\app\ChatGPT.exe"
CODEX_EXE = r"C:\Program Files\WindowsApps\OpenAI.Codex_26.1218.5643.0_x64__2p2nqsd0c76g0\app\resources\codex.exe"
RG_EXE = r"C:\Users\test\AppData\Local\OpenAI\Codex\bin\rg.exe"
OTHER_EXE = r"C:\Windows\System32\notepad.exe"
VALID_CFT = 134426435921594850


class TestStartCodexExecFilter(unittest.TestCase):
    def test_is_codex_exec_command(self):
        self.assertTrue(mod._is_codex_exec_command(CODEX_EXE, subprocess.list2cmdline([CODEX_EXE, "exec", "-C", r"C:\Dev\Codex\review-bridge\x"])))
        self.assertTrue(mod._is_codex_exec_command(CODEX_EXE, subprocess.list2cmdline([CODEX_EXE, "--profile", "p1", "-m", "gpt-6-astra", "exec", "-"])))
        self.assertTrue(mod._is_codex_exec_command(CODEX_EXE, subprocess.list2cmdline([CODEX_EXE, "--ignore-user-config", "-c", "a=b", "EXEC"])))
        self.assertFalse(mod._is_codex_exec_command(CODEX_EXE, subprocess.list2cmdline([CODEX_EXE, "app-server", "--listen", "stdio://"])))
        self.assertFalse(mod._is_codex_exec_command(CODEX_EXE, subprocess.list2cmdline([CODEX_EXE, "--", "exec"])))
        self.assertFalse(mod._is_codex_exec_command(CODEX_EXE, subprocess.list2cmdline([CODEX_EXE, "resume", "exec"])))
        self.assertFalse(mod._is_codex_exec_command(DESKTOP_EXE, subprocess.list2cmdline([DESKTOP_EXE, "exec"])))
        self.assertFalse(mod._is_codex_exec_command(CODEX_EXE, ""))

    def test_select_spares_exec_and_descendants_including_via_shell(self):
        rows = [
            {"ProcessId": 100, "ParentProcessId": 1, "ExecutablePath": DESKTOP_EXE, "CommandLine": DESKTOP_EXE, "CreationFileTime": VALID_CFT},
            {"ProcessId": 101, "ParentProcessId": 100, "ExecutablePath": CODEX_EXE, "CommandLine": f'"{CODEX_EXE}" app-server', "CreationFileTime": VALID_CFT + 1},
            {"ProcessId": 102, "ParentProcessId": 101, "ExecutablePath": RG_EXE, "CommandLine": f'"{RG_EXE}" foo', "CreationFileTime": VALID_CFT + 2},
            {"ProcessId": 200, "ParentProcessId": 50, "ExecutablePath": CODEX_EXE, "CommandLine": f'"{CODEX_EXE}" exec -C C:\\Dev\\Codex\\review-bridge\\r1 -', "CreationFileTime": VALID_CFT + 3},
            {"ProcessId": 201, "ParentProcessId": 200, "ExecutablePath": r"C:\Windows\System32\powershell.exe", "CommandLine": "powershell.exe -Command rg", "CreationFileTime": VALID_CFT + 4},
            {"ProcessId": 202, "ParentProcessId": 201, "ExecutablePath": RG_EXE, "CommandLine": f'"{RG_EXE}" bar', "CreationFileTime": VALID_CFT + 5},
            {"ProcessId": 300, "ParentProcessId": 1, "ExecutablePath": OTHER_EXE, "CommandLine": OTHER_EXE, "CreationFileTime": VALID_CFT + 6},
            {"ProcessId": True, "ParentProcessId": 1, "ExecutablePath": DESKTOP_EXE, "CommandLine": DESKTOP_EXE, "CreationFileTime": VALID_CFT},
            None,
        ]
        self.assertEqual(mod.select_codex_pids_to_kill(rows), [100, 101, 102])

    def test_ambiguous_codex_commandline_fails_closed_for_tree(self):
        for label, value in (("null", None), ("empty", ""), ("spaces", "   "), ("missing", object()), ("nonstring", 123)):
            with self.subTest(case=label):
                root = {"ProcessId": 200, "ParentProcessId": 1, "ExecutablePath": CODEX_EXE, "CreationFileTime": VALID_CFT}
                if label != "missing":
                    root["CommandLine"] = value
                rows = [
                    root,
                    {"ProcessId": 201, "ParentProcessId": 200, "ExecutablePath": r"C:\Windows\System32\powershell.exe", "CommandLine": "powershell.exe", "CreationFileTime": VALID_CFT + 1},
                    {"ProcessId": 202, "ParentProcessId": 201, "ExecutablePath": RG_EXE, "CommandLine": f'"{RG_EXE}" x', "CreationFileTime": VALID_CFT + 2},
                ]
                self.assertEqual(mod.select_codex_pids_to_kill(rows), [])

    def test_parent_child_cycle_preserves_protection(self):
        rows = [
            {"ProcessId": 100, "ParentProcessId": 1, "ExecutablePath": DESKTOP_EXE, "CommandLine": DESKTOP_EXE, "CreationFileTime": VALID_CFT},
            {"ProcessId": 200, "ParentProcessId": 203, "ExecutablePath": CODEX_EXE, "CommandLine": f'"{CODEX_EXE}" exec -', "CreationFileTime": VALID_CFT + 1},
            {"ProcessId": 201, "ParentProcessId": 200, "ExecutablePath": r"C:\Windows\System32\powershell.exe", "CommandLine": "powershell.exe", "CreationFileTime": VALID_CFT + 2},
            {"ProcessId": 202, "ParentProcessId": 201, "ExecutablePath": RG_EXE, "CommandLine": f'"{RG_EXE}" a', "CreationFileTime": VALID_CFT + 3},
            {"ProcessId": 203, "ParentProcessId": 202, "ExecutablePath": CODEX_EXE, "CommandLine": f'"{CODEX_EXE}" app-server', "CreationFileTime": VALID_CFT + 4},
        ]
        self.assertEqual(mod.select_codex_pids_to_kill(rows), [100])

    def test_are_helpers_running_and_kill_fail_closed_on_query_error(self):
        with mock.patch.object(mod, "_query_codex_process_rows", return_value=None):
            self.assertIsNone(mod.are_codex_helpers_running())
            self.assertFalse(mod.kill_codex_processes())

        only_exec = [
            {"ProcessId": 200, "ParentProcessId": 1, "ExecutablePath": CODEX_EXE, "CommandLine": f'"{CODEX_EXE}" exec -', "CreationFileTime": VALID_CFT},
        ]
        with mock.patch.object(mod, "_query_codex_process_rows", return_value=only_exec):
            self.assertFalse(mod.are_codex_helpers_running())
            with mock.patch.object(mod, "terminate_verified_process") as term_mock:
                self.assertTrue(mod.kill_codex_processes())
                term_mock.assert_not_called()

    def test_kill_passes_verified_identity_and_never_targets_exec(self):
        rows = [
            {"ProcessId": 100, "ParentProcessId": 1, "ExecutablePath": DESKTOP_EXE, "CommandLine": DESKTOP_EXE, "CreationFileTime": VALID_CFT},
            {"ProcessId": 200, "ParentProcessId": 1, "ExecutablePath": CODEX_EXE, "CommandLine": f'"{CODEX_EXE}" exec -', "CreationFileTime": VALID_CFT + 9},
        ]
        with mock.patch.object(mod, "_query_codex_process_rows", return_value=rows):
            with mock.patch.object(mod, "terminate_verified_process", return_value=True) as term_mock:
                self.assertTrue(mod.kill_codex_processes())
                term_mock.assert_called_once_with(100, VALID_CFT, DESKTOP_EXE)

    def test_kill_reports_failure_on_missing_creation_time_or_mismatch(self):
        self.assertFalse(mod.terminate_verified_process(100, None, DESKTOP_EXE))
        self.assertFalse(mod.terminate_verified_process(100, 0, DESKTOP_EXE))
        self.assertFalse(mod.terminate_verified_process(100, VALID_CFT, ""))
        rows = [
            {"ProcessId": 100, "ParentProcessId": 1, "ExecutablePath": DESKTOP_EXE, "CommandLine": DESKTOP_EXE},
        ]
        with mock.patch.object(mod, "_query_codex_process_rows", return_value=rows):
            self.assertFalse(mod.kill_codex_processes())

    def test_query_rows_handles_invalid_json_and_utf8(self):
        for payload in (b"", b"null", b'"bad"', b"\xff"):
            with mock.patch.object(mod.subprocess, "check_output", return_value=payload):
                self.assertIsNone(mod._query_codex_process_rows())
        sample = json.dumps({"ProcessId": 123, "ParentProcessId": 1, "ExecutablePath": DESKTOP_EXE, "CommandLine": DESKTOP_EXE, "CreationFileTime": VALID_CFT}).encode()
        with mock.patch.object(mod.subprocess, "check_output", return_value=sample):
            self.assertEqual(len(mod._query_codex_process_rows()), 1)

    def test_win32_handle_identity_on_disposable_child(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            # Query via real _query_codex_process_rows() to prove CIM CreationFileTime matches Win32 FILETIME!
            rows = mod._query_codex_process_rows()
            self.assertIsNotNone(rows)
            match = [r for r in rows if r.get("ProcessId") == proc.pid]
            self.assertEqual(len(match), 1)
            cft = match[0]["CreationFileTime"]
            exe = match[0]["ExecutablePath"]
            self.assertIsInstance(cft, int)
            self.assertGreater(cft, 0)
            # Wrong creation time -> MUST NOT terminate
            self.assertFalse(mod.terminate_verified_process(proc.pid, cft + 1, exe))
            self.assertIsNone(proc.poll())
            # Wrong executable path -> MUST NOT terminate
            self.assertFalse(mod.terminate_verified_process(proc.pid, cft, OTHER_EXE))
            self.assertIsNone(proc.poll())
            # Exact pinned identity -> terminates cleanly
            self.assertTrue(mod.terminate_verified_process(proc.pid, cft, exe))
            proc.wait(timeout=5)
            # Already exited -> clean no-op
            self.assertTrue(mod.terminate_verified_process(proc.pid, cft, exe))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_dead_owner_switch_lock_reaped_live_kept(self) -> None:
        import os
        import tempfile
        import time

        with tempfile.TemporaryDirectory() as tmp:
            lock_path = os.path.join(tmp, "switch.lock")
            # Live PID (current process) must stay active
            with open(lock_path, "w", encoding="utf-8") as f:
                json.dump({"ts": time.time(), "owner": "live", "pid": os.getpid()}, f)
            self.assertTrue(mod.is_switch_in_progress(lock_path, ttl_sec=35.0))
            self.assertTrue(os.path.exists(lock_path))

            # Disposable real subprocess that exits -> dead PID must be reaped immediately
            dead_proc = subprocess.Popen([sys.executable, "-c", "pass"])
            dead_pid = dead_proc.pid
            dead_proc.wait(timeout=5)
            with open(lock_path, "w", encoding="utf-8") as f:
                json.dump({"ts": time.time(), "owner": "dead", "pid": dead_pid}, f)
            self.assertFalse(mod.is_switch_in_progress(lock_path, ttl_sec=35.0))
            self.assertFalse(os.path.exists(lock_path))

    def test_launcher_rechecks_switch_lock_after_is_codex_running(self) -> None:
        # Simulate the exact TOCTOU race:
        #   1) First is_switch_in_progress() -> False (before SwitchWorker acquires lock)
        #   2) is_codex_running() -> False (during PowerShell call, SwitchWorker acquired lock & killed Codex)
        #   3) Post-check is_switch_in_progress() -> True (must NOT break or kill overlay!)
        #   4) Next loop iteration: Codex is back running; then cleanly exits with no lock
        switch_seq = iter([False, True, False, False])
        running_seq = iter([False, False])
        overlay_proc = mock.Mock()
        overlay_proc.poll.return_value = None
        spawned_proc = mock.Mock()
        with (
            mock.patch.object(mod, "find_codex_exe", return_value=r"C:\fake\ChatGPT.exe"),
            mock.patch.object(mod, "_acquire_launcher_mutex", return_value=12345),
            mock.patch.object(mod, "_release_launcher_mutex"),
            mock.patch.object(mod.subprocess, "Popen", return_value=spawned_proc),
            mock.patch.object(mod, "start_limits_overlay", return_value=overlay_proc),
            mock.patch.object(mod, "stop_limits_overlay") as mock_stop,
            mock.patch.object(mod, "is_switch_in_progress", side_effect=lambda: next(switch_seq)),
            mock.patch.object(mod, "is_codex_running", side_effect=lambda: next(running_seq)),
            mock.patch.object(mod.time, "sleep"),
            mock.patch.object(sys, "argv", ["start_codex.pyw"]),
        ):
            rc = mod.main()
        self.assertEqual(rc, 0)
        # Overlay was stopped ONLY once at final real exit (2nd is_codex_running() == False)
        self.assertEqual(mock_stop.call_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
