# -*- coding: utf-8 -*-
"""
Isolated unit, negative, and edge-case tests for codex-limits and codex-launcher integration.
Never reads or modifies real %USERPROFILE%\\.codex or %USERPROFILE%\\.codex-slots.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(ROOT)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
LAUNCHER_DIR = os.path.join(REPO_ROOT, "codex-launcher")
if LAUNCHER_DIR not in sys.path:
    sys.path.insert(0, LAUNCHER_DIR)

import codex_limits_core as core
import window_tracker as wt


class TestFormattingAndClassification(unittest.TestCase):
    def test_sanitize_text_redacts_secrets(self) -> None:
        raw = "Error for alice@example.com Bearer abcdef123456 eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF123456"
        clean = core.sanitize_text(raw)
        self.assertNotIn("alice@example.com", clean)
        self.assertNotIn("abcdef123456", clean)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", clean)
        self.assertIn("<redacted-email>", clean)
        self.assertIn("<redacted>", clean)
        self.assertIn("<redacted-jwt>", clean)

    def test_format_reset_eta_edge_cases(self) -> None:
        now = 1_800_000_000.0
        self.assertEqual(core.format_reset_eta(None, now=now), "")
        self.assertEqual(core.format_reset_eta(int(now - 10), now=now), "resets now")
        self.assertEqual(core.format_reset_eta(int(now - 10), now=now, lang="ru"), "сброс сейчас")
        self.assertEqual(core.format_reset_eta(int(now + 20), now=now, lang="ru"), "сброс <1м")
        self.assertEqual(core.format_reset_eta(int(now + 15 * 60), now=now, lang="ru"), "сброс через 15м")
        self.assertEqual(core.format_reset_eta(int(now + 3 * 3600 + 44 * 60), now=now, lang="ru"), "сброс через 3ч 44м")
        self.assertEqual(core.format_reset_eta(int(now + 6 * 86400 + 22 * 3600), now=now, lang="ru"), "сброс через 6д 22ч")
        self.assertEqual(core.format_reset_eta(int(now + 2 * 86400), now=now, lang="ru"), "сброс через 2д")

    def test_format_updated_time_gmt5(self) -> None:
        # 2026-12-22 16:29:00 UTC -> 21:29 GMT+5
        from datetime import datetime, timezone
        ts = datetime(2026, 12, 22, 16, 29, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(core.format_updated_time(ts), "21:29")
        self.assertEqual(core.format_updated_time(None), "")

    def test_log_event_sanitizes_and_rotates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lp = os.path.join(tmp, "limits.log")
            core.log_event("err alice@example.com Bearer tok987654", log_path=lp)
            with open(lp, "r", encoding="utf-8") as f:
                txt = f.read()
            self.assertIn("GMT+5", txt)
            self.assertNotIn("alice@example.com", txt)
            self.assertNotIn("tok987654", txt)
            # Trigger rotation
            with open(lp, "w", encoding="utf-8") as f:
                f.write(("line\n" * 60000))
            core.log_event("after rotate", log_path=lp)
            self.assertLess(os.path.getsize(lp), 10000)
            with open(lp, "r", encoding="utf-8") as f:
                self.assertIn("after rotate", f.read())

    def test_slot_state_and_summary(self) -> None:
        s1 = core.SlotStatus(1, "S1", signed_in=True, is_active=True, primary=core.LimitWindow(100, 300, 1))
        s2 = core.SlotStatus(2, "S2", signed_in=True, primary=core.LimitWindow(85, 300, 1))
        s3 = core.SlotStatus(3, "S3", signed_in=True, primary=core.LimitWindow(20, 300, 1))
        s4 = core.SlotStatus(4, "S4", signed_in=True, ordinary_usage_allowed=False, primary=core.LimitWindow(50, 300, 1))
        s5 = core.SlotStatus(5, "S5", signed_in=False)

        self.assertEqual(s1.state, "exhausted")
        self.assertEqual(s2.state, "warn")
        self.assertEqual(s3.state, "free")
        self.assertEqual(s4.state, "exhausted")
        self.assertEqual(s5.state, "empty")

        summary = core.compute_summary([s1, s2, s3, s4, s5], display_mode="used")
        self.assertEqual(summary["free_count"], 2)
        self.assertEqual(summary["signed_count"], 4)
        self.assertEqual(summary["active_pct"], 100)
        self.assertEqual(summary["badge_state"], "exhausted")

        summary_rem = core.compute_summary([s1, s2, s3, s4, s5], display_mode="remaining")
        self.assertEqual(summary_rem["active_pct"], 0)
        self.assertEqual(summary_rem["active_used_pct"], 100)

    def test_pro_single_window_and_error_state(self) -> None:
        s_pro = core.SlotStatus(1, "Pro", signed_in=True, is_active=True, plan_type="pro", secondary=core.LimitWindow(14, 10080, 1))
        self.assertEqual(s_pro.state, "free")
        self.assertEqual(core.compute_summary([s_pro], display_mode="used")["active_pct"], 14)
        self.assertEqual(core.compute_summary([s_pro], display_mode="remaining")["active_pct"], 86)

        s_err = core.SlotStatus(2, "Err", signed_in=True, error="timeout")
        self.assertEqual(s_err.state, "error")

    def test_display_mode_persistence_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            slots_root = os.path.join(tmp, "slots")
            codex_home = os.path.join(tmp, "codex_home")
            os.makedirs(codex_home, exist_ok=True)
            store = core.SlotStore(slots_root, codex_home)
            self.assertEqual(store.get_ui_config().display_mode, "remaining")
            store.update_display_mode("used")
            store2 = core.SlotStore(slots_root, codex_home)
            self.assertEqual(store2.get_ui_config().display_mode, "used")
            store2.update_display_mode("invalid")
            self.assertEqual(store2.get_ui_config().display_mode, "remaining")

    def test_badge_geometry_clamping(self) -> None:
        # 2880x1800 @ 225% DPI (RedmiBook Pro 14): badge 90x26 logical = 203x59 physical
        x1_p, y1_p, x2_p, y2_p = wt.compute_badge_geometry((0, 0, 2880, 1700), 2.25, 203, 59, 148, 6)
        self.assertEqual(x2_p - x1_p, 203)
        self.assertEqual(y2_p - y1_p, 59)
        self.assertEqual(x2_p, 2880 - round(148 * 2.25))
        self.assertEqual(y1_p, round(6 * 2.25))
        # Physical -> Qt logical must land cleanly inside 1280x800
        lx, ly = wt.physical_to_logical(x1_p, y1_p, 2.25)
        self.assertGreater(lx, 900)
        self.assertLess(lx + 90, 1280)
        self.assertEqual(ly, 6)
        # Very narrow window should clamp to left margin instead of going off-screen
        nx1, _, _, _ = wt.compute_badge_geometry((100, 50, 220, 400), 1.0, 90, 26, 148, 6)
        self.assertGreaterEqual(nx1, 112)


class TestSlotStoreIsolated(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="codex_slots_test_")
        self.slots_root = os.path.join(self.tmp.name, "slots")
        self.codex_home = os.path.join(self.tmp.name, "codex_home")
        os.makedirs(self.codex_home, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_auth(self, path: str, payload: dict) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        enriched = dict(payload)
        if "dummy" in enriched and "OPENAI_API_KEY" not in enriched:
            enriched["OPENAI_API_KEY"] = f"DUMMY_TEST_KEY_{enriched['dummy']}"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(enriched, f)

    def test_corrupt_metadata_recovers_safely(self) -> None:
        os.makedirs(self.slots_root, exist_ok=True)
        with open(os.path.join(self.slots_root, "slots.json"), "w", encoding="utf-8") as f:
            f.write("{broken json")
        store = core.SlotStore(self.slots_root, self.codex_home)
        self.assertEqual(len(store.get_slots()), 5)
        self.assertIsNone(store.get_active_slot())

    def test_auto_import_and_no_destructive_delete(self) -> None:
        live = os.path.join(self.codex_home, "auth.json")
        self._write_auth(live, {"dummy": "acct1"})
        store = core.SlotStore(self.slots_root, self.codex_home)
        imported = store.import_live_auth_if_needed()
        self.assertEqual(imported, 1)
        self.assertTrue(os.path.isfile(live))
        self.assertTrue(store.has_slot_auth(1))
        self.assertEqual(store.effective_home_for_slot(1), self.codex_home)
        self.assertEqual(store.effective_home_for_slot(2), store.slot_dir(2))

    def test_switch_sync_and_fingerprint_mismatch_guard(self) -> None:
        live = os.path.join(self.codex_home, "auth.json")
        self._write_auth(live, {"dummy": "acct1_rotated"})
        store = core.SlotStore(self.slots_root, self.codex_home)
        store.import_live_auth_if_needed()
        store.set_slot_fingerprint(1, "fp1")

        # External change with different fingerprint must NOT overwrite slot 1
        self._write_auth(live, {"dummy": "acct_external"})
        self.assertFalse(store.sync_live_to_active_slot(live_fingerprint="fp_other"))
        self.assertFalse(store.sync_live_to_active_slot(live_fingerprint=None))
        with open(store.slot_auth_path(1), "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["dummy"], "acct1_rotated")

        # Prepare slot 2 and switch (even with stale cached fp-A, must NOT overwrite slot 1)
        self._write_auth(store.slot_auth_path(2), {"dummy": "acct2"})
        ok, err = store.apply_slot_to_live(2, live_fingerprint="fp1")
        self.assertTrue(ok, err)
        self.assertEqual(store.get_active_slot(), 2)
        with open(store.slot_auth_path(1), "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["dummy"], "acct1_rotated")
        with open(live, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["dummy"], "acct2")
        # Backup retained previous live auth
        with open(store.backup_auth_path, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["dummy"], "acct_external")

    def test_metadata_save_failure_rolls_back_live_and_memory(self) -> None:
        live = os.path.join(self.codex_home, "auth.json")
        self._write_auth(live, {"dummy": "acct1"})
        store = core.SlotStore(self.slots_root, self.codex_home)
        store.import_live_auth_if_needed()
        self._write_auth(store.slot_auth_path(2), {"dummy": "acct2"})
        with mock.patch.object(store, "save", side_effect=OSError("disk full")):
            ok, err = store.apply_slot_to_live(2)
        self.assertFalse(ok)
        self.assertIn("OSError", err)
        self.assertEqual(store.get_active_slot(), 1)
        with open(live, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["dummy"], "acct1")

    def test_corrupt_target_rejected_without_touching_live(self) -> None:
        live = os.path.join(self.codex_home, "auth.json")
        self._write_auth(live, {"dummy": "acct1"})
        store = core.SlotStore(self.slots_root, self.codex_home)
        store.import_live_auth_if_needed()
        os.makedirs(store.slot_dir(2), exist_ok=True)
        with open(store.slot_auth_path(2), "wb") as f:
            f.write(b"{broken json")
        ok, _err = store.apply_slot_to_live(2)
        self.assertFalse(ok)
        with open(live, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["dummy"], "acct1")

    def test_switch_lock_ownership(self) -> None:
        first = core.SwitchLock(self.slots_root)
        second = core.SwitchLock(self.slots_root)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        second.release()  # must NOT remove first's lock
        self.assertTrue(core.is_switch_lock_active(self.slots_root))
        first.release()
        self.assertFalse(core.is_switch_lock_active(self.slots_root))

    def test_sanitize_structured_secrets_and_unknown_usage(self) -> None:
        raw = json.dumps({"refresh_token": "SECRET_RT_999", "userId": "usr_xyz", "api_key": "sk-1234567890abcdef"})
        clean = core.sanitize_text(raw)
        self.assertNotIn("SECRET_RT_999", clean)
        self.assertNotIn("usr_xyz", clean)
        self.assertNotIn("sk-1234567890abcdef", clean)
        st = core._parse_rpc_response(
            {"result": {"account": {"planType": "plus"}}},
            {"result": {"rateLimits": {"primary": {"usedPercent": "not-a-number", "windowDurationMins": 300}}}},
            1,
            "S1",
            True,
        )
        self.assertNotEqual(st.state, "free")
        self.assertEqual(st.state, "error")

        st_empty = core._parse_rpc_response(
            {"result": {"account": {"planType": "plus"}}},
            {"result": {"rateLimits": {}}},
            1,
            "S1",
            True,
        )
        self.assertNotEqual(st_empty.state, "free")

    def test_switch_rollback_on_copy_failure(self) -> None:
        live = os.path.join(self.codex_home, "auth.json")
        self._write_auth(live, {"dummy": "acct1"})
        store = core.SlotStore(self.slots_root, self.codex_home)
        store.import_live_auth_if_needed()
        self._write_auth(store.slot_auth_path(2), {"dummy": "acct2"})

        orig_copy = core._atomic_copy_file
        calls = {"n": 0}

        def fail_on_target_copy(src: str, dst: str) -> None:
            calls["n"] += 1
            if src == store.slot_auth_path(2) and dst == live:
                raise OSError("disk full")
            orig_copy(src, dst)

        with mock.patch.object(core, "_atomic_copy_file", side_effect=fail_on_target_copy):
            ok, err = store.apply_slot_to_live(2)
        self.assertFalse(ok)
        self.assertIn("OSError", err)
        self.assertEqual(store.get_active_slot(), 1)
        with open(live, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["dummy"], "acct1")

    def test_duplicate_detection_rename_and_clear(self) -> None:
        store = core.SlotStore(self.slots_root, self.codex_home)
        self.assertTrue(store.rename_slot(2, "Рабочий"))
        self.assertFalse(store.rename_slot(2, "   "))
        self.assertFalse(store.rename_slot(99, "Bad"))
        self._write_auth(store.slot_auth_path(2), {"dummy": "x"})
        s1 = core.SlotStatus(1, "A", signed_in=True, account_fingerprint="same")
        s2 = core.SlotStatus(2, "B", signed_in=True, account_fingerprint="same")
        store.mark_duplicates([s1, s2])
        self.assertIsNone(s1.duplicate_of)
        self.assertEqual(s2.duplicate_of, 1)
        store.clear_slot(2)
        self.assertFalse(store.has_slot_auth(2))

    def test_switch_lock_ttl(self) -> None:
        lock = core.SwitchLock(self.slots_root)
        lock.acquire()
        self.assertTrue(core.is_switch_lock_active(self.slots_root, ttl_sec=30))
        lock.release()
        self.assertFalse(core.is_switch_lock_active(self.slots_root, ttl_sec=30))

        # Stale lock should auto-expire and be removed
        os.makedirs(self.slots_root, exist_ok=True)
        with open(lock.path, "w", encoding="utf-8") as f:
            f.write(str(time.time() - 120))
        self.assertFalse(core.is_switch_lock_active(self.slots_root, ttl_sec=30))
        self.assertFalse(os.path.exists(lock.path))

    def test_switch_empty_slot_rejected(self) -> None:
        store = core.SlotStore(self.slots_root, self.codex_home)
        ok, err = store.apply_slot_to_live(3)
        self.assertFalse(ok)
        self.assertIn("нет входа", err)


class TestQueryCodexHomeMocked(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="codex_rpc_test_")
        self.home = os.path.join(self.tmp.name, "slot")
        os.makedirs(self.home, exist_ok=True)
        with open(os.path.join(self.home, "auth.json"), "w", encoding="utf-8") as f:
            f.write("{}")
        self.fake_exe = os.path.join(self.tmp.name, "codex.exe")
        with open(self.fake_exe, "w", encoding="utf-8") as f:
            f.write("")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_fake_proc(self, lines: list[str]):
        class FakeStream:
            def __init__(self, items: list[str]) -> None:
                self._items = list(items)

            def readline(self) -> str:
                if not self._items:
                    return ""
                return self._items.pop(0) + "\n"

            def write(self, _s: str) -> None:
                pass

            def flush(self) -> None:
                pass

        class FakeProc:
            def __init__(self, out_lines: list[str]) -> None:
                self.stdin = FakeStream([])
                self.stdout = FakeStream(out_lines)
                self.terminated = False

            def poll(self):
                return 0 if self.terminated else None

            def terminate(self) -> None:
                self.terminated = True

            def kill(self) -> None:
                self.terminated = True

            def wait(self, timeout=None) -> int:
                return 0

        return FakeProc(lines)

    def test_happy_path_and_noise_lines(self) -> None:
        fake = self._make_fake_proc([
            "not json warning line",
            json.dumps({"id": 1, "result": {"codexHome": self.home}}),
            json.dumps({"method": "notification/ignored", "params": {}}),
            json.dumps({"id": 2, "result": {"account": {"type": "chatgpt", "email": "bob@example.com", "planType": "plus"}, "userId": "u-123"}}),
            json.dumps({
                "id": 3,
                "result": {
                    "ordinaryUsageAllowed": True,
                    "rateLimits": {
                        "primary": {"usedPercent": 42, "windowDurationMins": 300, "resetsAt": 1900000000},
                        "secondary": {"usedPercent": 11, "windowDurationMins": 10080, "resetsAt": 1900500000},
                        "spendControlReached": False,
                        "planType": "plus",
                    },
                },
            }),
        ])
        with mock.patch("subprocess.Popen", return_value=fake):
            st = core.query_codex_home(self.fake_exe, self.home, slot_id=1, label="S1", is_active=True)
        self.assertTrue(fake.terminated)
        self.assertTrue(st.signed_in)
        self.assertEqual(st.plan_type, "plus")
        self.assertEqual(st.primary.used_percent, 42)
        self.assertEqual(st.secondary.used_percent, 11)
        self.assertTrue(st.account_fingerprint)
        self.assertNotIn("bob@example.com", repr(st))
        self.assertNotIn("u-123", repr(st))

    def test_auth_required_and_redacted_error(self) -> None:
        fake = self._make_fake_proc([
            json.dumps({"id": 1, "result": {}}),
            json.dumps({"id": 2, "result": {"account": {"type": "chatgpt", "planType": "plus"}}}),
            json.dumps({"id": 3, "error": {"code": -32600, "message": "codex account authentication required to read rate limits"}}),
        ])
        with mock.patch("subprocess.Popen", return_value=fake):
            st = core.query_codex_home(self.fake_exe, self.home, slot_id=1, label="S1")
        self.assertFalse(st.signed_in)
        self.assertEqual(st.error, "")

        fake_err = self._make_fake_proc([
            json.dumps({"id": 1, "result": {}}),
            json.dumps({"id": 2, "result": {"account": {"type": "chatgpt", "planType": "plus"}}}),
            json.dumps({"id": 3, "error": {"code": -32000, "message": "failed for user@secret.com Bearer tok123456"}}),
        ])
        with mock.patch("subprocess.Popen", return_value=fake_err):
            st2 = core.query_codex_home(self.fake_exe, self.home, slot_id=1, label="S1")
        self.assertEqual(st2.state, "error")
        self.assertNotIn("user@secret.com", st2.error)
        self.assertNotIn("tok123456", st2.error)

    def test_missing_codex_exe(self) -> None:
        st = core.query_codex_home(None, self.home, slot_id=1, label="S1")
        self.assertEqual(st.state, "error")
        self.assertIn("codex.exe", st.error)

    def test_empty_home_skips_spawn(self) -> None:
        empty_dir = os.path.join(self.tmp.name, "empty")
        os.makedirs(empty_dir, exist_ok=True)
        with mock.patch("subprocess.Popen") as popen_mock:
            st = core.query_codex_home(self.fake_exe, empty_dir, slot_id=2, label="S2")
        popen_mock.assert_not_called()
        self.assertFalse(st.signed_in)

    def test_timeout_terminates_process(self) -> None:
        class SlowProc:
            def __init__(self) -> None:
                self.stdin = mock.MagicMock()
                self.stdout = mock.MagicMock()
                self.stdout.readline.side_effect = self._hang
                self.terminated = False

            def _hang(self) -> str:
                time.sleep(3.0)
                return ""

            def poll(self):
                return 0 if self.terminated else None

            def terminate(self) -> None:
                self.terminated = True

            def kill(self) -> None:
                self.terminated = True

            def wait(self, timeout=None) -> int:
                return 0

        slow = SlowProc()
        with mock.patch("subprocess.Popen", return_value=slow):
            st = core.query_codex_home(self.fake_exe, self.home, slot_id=1, label="S1", timeout_sec=0.3)
        self.assertTrue(slow.terminated)
        self.assertEqual(st.state, "error")

    def test_win32_fail_closed_and_topmost_occlusion(self) -> None:
        with mock.patch.object(wt.kernel32, "CreateToolhelp32Snapshot", return_value=0):
            self.assertIsNone(wt.get_codex_related_pids())
            self.assertFalse(wt.terminate_codex_desktop_processes(timeout_sec=0.5))

        with (
            mock.patch.object(wt.user32, "IsWindow", return_value=True),
            mock.patch.object(wt.user32, "GetForegroundWindow", return_value=10),
            mock.patch.object(wt.user32, "GetWindow", side_effect=lambda hwnd, *_: 20 if hwnd == 10 else 0),
            mock.patch.object(wt.user32, "IsWindowVisible", return_value=True),
            mock.patch.object(wt.user32, "IsIconic", return_value=False),
            mock.patch.object(wt, "is_window_cloaked", return_value=False),
            mock.patch.object(wt, "_get_class_name", return_value="TopMostPopup"),
            mock.patch.object(wt, "get_window_rect", return_value=(0, 0, 500, 500)),
        ):
            self.assertTrue(wt.is_region_occluded(10, (5, 5, 100, 35), set()))


class TestLauncherIntegration(unittest.TestCase):
    def test_launcher_switch_lock_helper(self) -> None:
        # Import start_codex.pyw via importlib since it has .pyw extension
        import importlib.machinery
        import importlib.util

        path = os.path.join(LAUNCHER_DIR, "start_codex.pyw")
        loader = importlib.machinery.SourceFileLoader("start_codex_mod", path)
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            lp = os.path.join(tmp, "switch.lock")
            self.assertFalse(mod.is_switch_in_progress(lp, ttl_sec=30))
            with open(lp, "w", encoding="utf-8") as f:
                f.write(str(time.time()))
            self.assertTrue(mod.is_switch_in_progress(lp, ttl_sec=30))
            with open(lp, "w", encoding="utf-8") as f:
                f.write(str(time.time() - 60))
            self.assertFalse(mod.is_switch_in_progress(lp, ttl_sec=30))
            self.assertFalse(os.path.exists(lp))


class TestQtThreadLifecycle(unittest.TestCase):
    def test_switch_worker_signal_before_finally_does_not_abort(self) -> None:
        """Regression test for Qt6Core 0xc0000409 when worker ref is dropped before run() exits."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QEventLoop, QThread, QTimer, Signal
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        held: set[QThread] = set()
        state = {"done": False, "released": False}

        class SlowFinallyWorker(QThread):
            customDone = Signal(bool)

            def run(self) -> None:
                self.customDone.emit(True)
                time.sleep(0.15)  # simulates finally: lock.release()

        worker = SlowFinallyWorker()
        held.add(worker)

        def on_custom_done(_ok: bool) -> None:
            state["done"] = True
            # Must NOT drop from held here!

        def on_finished() -> None:
            held.discard(worker)
            state["released"] = True
            worker.deleteLater()

        worker.customDone.connect(on_custom_done)
        worker.finished.connect(on_finished)

        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        QTimer.singleShot(2000, loop.quit)
        worker.start()
        loop.exec()
        app.processEvents()

        self.assertTrue(state["done"])
        self.assertTrue(state["released"])
        self.assertEqual(len(held), 0)


class TestRound2Hardening(unittest.TestCase):
    def test_auth_header_and_metadata_sanitization(self) -> None:
        self.assertNotIn("OPAQUE_987", core.sanitize_text("Authorization: Bearer OPAQUE_987"))
        with tempfile.TemporaryDirectory() as tmp:
            store = core.SlotStore(os.path.join(tmp, "slots"), os.path.join(tmp, "live"))
            store.rename_slot(1, "alice@example.test")
            with open(store.meta_path, "r", encoding="utf-8") as f:
                self.assertNotIn("alice@example.test", f.read())
            store.set_slot_fingerprint(1, "NOT-HEX-SECRET!")
            self.assertEqual(store.get_slots()[0]["fingerprint"], "")

    def test_validate_auth_rejects_empty_tokens_obj(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "auth.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write('{"tokens":{}}')
            self.assertFalse(core.validate_auth_file(p)[0])

    def test_rotation_preserved_across_two_switches_and_crash_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = core.SlotStore(os.path.join(tmp, "slots"), os.path.join(tmp, "live"))

            def put(path: str, val: str) -> None:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"OPENAI_API_KEY": f"DUMMY_TEST_KEY_{val}", "dummy": val}, f)

            put(store.live_auth_path(), "A-old")
            store.import_live_auth_if_needed()
            put(store.slot_auth_path(2), "B")
            put(store.slot_auth_path(3), "C")
            put(store.live_auth_path(), "A-new")
            self.assertTrue(store.apply_slot_to_live(2)[0])
            self.assertTrue(store.apply_slot_to_live(3)[0])
            paths = [store.slot_auth_path(1), store.backup_auth_path, store.live_auth_path()]
            found_a_new = False
            for x in paths:
                with open(x, "r", encoding="utf-8") as f:
                    if "A-new" in f.read():
                        found_a_new = True
                        break
            self.assertTrue(found_a_new)
            self.assertTrue(os.path.isdir(store.recovery_dir))

        # Crash recovery via pending_switch.json
        with tempfile.TemporaryDirectory() as tmp:
            store = core.SlotStore(os.path.join(tmp, "slots"), os.path.join(tmp, "live"))
            os.makedirs(os.path.dirname(store.live_auth_path()), exist_ok=True)
            with open(store.live_auth_path(), "w", encoding="utf-8") as f:
                json.dump({"OPENAI_API_KEY": "DUMMY_TEST_KEY_A", "dummy": "A"}, f)
            store.import_live_auth_if_needed()
            os.makedirs(store.slot_dir(2), exist_ok=True)
            with open(store.slot_auth_path(2), "w", encoding="utf-8") as f:
                json.dump({"OPENAI_API_KEY": "DUMMY_TEST_KEY_B", "dummy": "B"}, f)
            with mock.patch.object(store, "save", side_effect=KeyboardInterrupt):
                try:
                    store.apply_slot_to_live(2)
                except KeyboardInterrupt:
                    pass
            recovered = core.SlotStore(store.slots_root, store.codex_home)
            expected = {1: "A", 2: "B"}[recovered.get_active_slot()]
            with open(recovered.live_auth_path(), "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["dummy"], expected)

    def test_round3_tx_rollback_isolation_and_quarantine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = core.SlotStore(os.path.join(tmp, "slots"), os.path.join(tmp, "live"))

            def put(path: str, val: str) -> None:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"OPENAI_API_KEY": f"DUMMY_TEST_KEY_{val}", "dummy": val}, f)

            put(store.live_auth_path(), "A-old")
            store.import_live_auth_if_needed()
            put(store.slot_auth_path(2), "B")
            put(store.slot_auth_path(3), "C")
            put(store.live_auth_path(), "A-new")
            self.assertTrue(store.apply_slot_to_live(2)[0])

            # 1. Rollback on B->C save failure restores B (NOT A-new)
            with mock.patch.object(store, "save", side_effect=OSError("disk full")):
                self.assertFalse(store.apply_slot_to_live(3)[0])
            self.assertEqual(store.get_active_slot(), 2)
            with open(store.live_auth_path(), "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["dummy"], "B")

            # 2. Crash before live replace keeps B
            orig_copy = core._atomic_copy_file

            def crash(src: str, dst: str) -> None:
                if src == store.slot_auth_path(3) and dst == store.live_auth_path():
                    raise KeyboardInterrupt
                orig_copy(src, dst)

            with mock.patch.object(core, "_atomic_copy_file", side_effect=crash):
                with self.assertRaises(KeyboardInterrupt):
                    store.apply_slot_to_live(3)
            recovered = core.SlotStore(store.slots_root, store.codex_home)
            self.assertEqual(recovered.get_active_slot(), 2)
            with open(recovered.live_auth_path(), "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["dummy"], "B")

            # 3. Recovery failure quarantines journal and blocks subsequent switches
            with mock.patch.object(core, "_atomic_copy_file", side_effect=crash):
                with self.assertRaises(KeyboardInterrupt):
                    recovered.apply_slot_to_live(3)
            with open(recovered.pending_tx_path, "rb") as f:
                before = f.read()
            with mock.patch.object(core, "_file_sha256", side_effect=OSError("io fail")):
                blocked = core.SlotStore(store.slots_root, store.codex_home)
            self.assertTrue(blocked.recovery_blocked)
            self.assertFalse(blocked.apply_slot_to_live(1)[0])
            with open(blocked.pending_tx_path, "rb") as f:
                self.assertEqual(f.read(), before)

    def test_round3_shape_bool_and_cleanup_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "auth.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write('{"unexpected":"not-credentials"}')
            self.assertFalse(core.validate_auth_file(p)[0])

            # Official ChatGPT OAuth schema: OPENAI_API_KEY explicitly null with valid tokens
            with open(p, "w", encoding="utf-8") as f:
                json.dump({
                    "auth_mode": "chatgpt",
                    "OPENAI_API_KEY": None,
                    "tokens": {
                        "access_token": "DUMMY_A",
                        "refresh_token": "DUMMY_R",
                        "id_token": "DUMMY_I",
                    },
                }, f)
            self.assertTrue(core.validate_auth_file(p)[0])
            # Omitted OPENAI_API_KEY with valid tokens
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"tokens": {"access_token": "DUMMY_A"}}, f)
            self.assertTrue(core.validate_auth_file(p)[0])
            # Null-only without tokens must be rejected
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"OPENAI_API_KEY": None}, f)
            self.assertFalse(core.validate_auth_file(p)[0])
            # Empty string API key alongside tokens must be rejected
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"OPENAI_API_KEY": "", "tokens": {"access_token": "DUMMY_A"}}, f)
            self.assertFalse(core.validate_auth_file(p)[0])

            st = core._parse_rpc_response(
                {"result": {"account": {}}},
                {"result": {"ordinaryUsageAllowed": "not-a-boolean", "rateLimits": {"primary": {"usedPercent": 1}}}},
                1,
                "A",
                True,
            )
            self.assertNotEqual(st.state, "free")

            cli = os.path.join(tmp, "fake-cli")
            with open(cli, "w", encoding="utf-8") as f:
                f.write("")
            proc = mock.Mock()
            proc.poll.return_value = 0
            reader = mock.Mock()
            reader.read_id.side_effect = [
                {"result": {}},
                {"result": {"account": {}}},
                {"result": {"rateLimits": {"primary": {"usedPercent": 1}}}},
            ]
            reader.close.return_value = False
            with (
                mock.patch.object(core, "_JsonRpcStreamReader", return_value=reader),
                mock.patch.object(core.subprocess, "Popen", return_value=proc),
            ):
                st2 = core.query_codex_home(cli, tmp, 1, "A")
            self.assertNotEqual(st2.state, "free")

    def test_round4_unknown_live_quarantine_and_evidence_retention(self) -> None:
        # 1. Unknown fresh live after crash (had_live=True) must NOT be overwritten
        with tempfile.TemporaryDirectory() as tmp:
            store = core.SlotStore(os.path.join(tmp, "slots"), os.path.join(tmp, "live"))

            def put(path: str, val: str) -> None:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"OPENAI_API_KEY": f"DUMMY_KEY_{val}", "dummy": val}, f)

            put(store.live_auth_path(), "A")
            store.import_live_auth_if_needed()
            store.set_slot_fingerprint(1, "a1")
            put(store.slot_auth_path(2), "B")
            orig_copy = core._atomic_copy_file

            def crash(src: str, dst: str) -> None:
                if src == store.slot_auth_path(2) and dst == store.live_auth_path():
                    raise KeyboardInterrupt
                orig_copy(src, dst)

            with mock.patch.object(core, "_atomic_copy_file", side_effect=crash):
                with self.assertRaises(KeyboardInterrupt):
                    store.apply_slot_to_live(2)
            put(store.live_auth_path(), "fresh-C")
            with open(store.live_auth_path(), "rb") as f:
                before = f.read()
            rec = core.SlotStore(store.slots_root, store.codex_home)
            self.assertTrue(rec.recovery_blocked)
            with open(rec.live_auth_path(), "rb") as f:
                self.assertEqual(f.read(), before)
            self.assertFalse(rec.sync_live_to_active_slot("a1"))
            self.assertFalse(rec.clear_slot(2))
            self.assertIsNone(rec.import_live_auth_if_needed())

        # 2. Failed journal delete retains tx_rollback_backup.json and returns False
        with tempfile.TemporaryDirectory() as tmp:
            store = core.SlotStore(os.path.join(tmp, "slots"), os.path.join(tmp, "live"))
            os.makedirs(os.path.dirname(store.live_auth_path()), exist_ok=True)
            with open(store.live_auth_path(), "w", encoding="utf-8") as f:
                json.dump({"OPENAI_API_KEY": "DUMMY_KEY_A", "dummy": "A"}, f)
            store.import_live_auth_if_needed()
            os.makedirs(store.slot_dir(2), exist_ok=True)
            with open(store.slot_auth_path(2), "w", encoding="utf-8") as f:
                json.dump({"OPENAI_API_KEY": "DUMMY_KEY_B", "dummy": "B"}, f)
            orig_rm = os.remove

            def fail_rm(path, *args, **kw):
                if str(path) == str(store.pending_tx_path):
                    raise OSError("sharing violation")
                return orig_rm(path, *args, **kw)

            with mock.patch.object(core.os, "remove", side_effect=fail_rm):
                ok, _ = store.apply_slot_to_live(2)
            self.assertFalse(ok)
            self.assertTrue(store.recovery_blocked)
            self.assertTrue(os.path.exists(store.pending_tx_path))
            self.assertTrue(os.path.exists(store.tx_backup_path))

    def test_reader_close_bounded_on_real_pipe(self) -> None:
        import io
        import threading
        import types

        r, w = os.pipe()
        stream = io.open(r, "r", encoding="utf-8")
        reader = core._JsonRpcStreamReader(types.SimpleNamespace(stdout=stream))
        time.sleep(0.05)
        done = threading.Event()
        closer = threading.Thread(target=lambda: (reader.close(0.05), done.set()), daemon=True)
        try:
            closer.start()
            self.assertTrue(done.wait(0.35), "reader.close() blocked on open pipe writer")
        finally:
            os.close(w)
            closer.join(2)
            reader._thread.join(2)

    def test_partial_invalid_and_clock_jump_and_allowlist(self) -> None:
        st = core._parse_rpc_response(
            {"result": {"account": {"planType": "plus"}}},
            {"result": {"rateLimits": {"primary": {"usedPercent": 1}, "secondary": {"usedPercent": "bad"}}}},
            1,
            "S1",
            True,
        )
        self.assertNotEqual(st.state, "free")
        with tempfile.TemporaryDirectory() as tmp:
            lock = core.SwitchLock(tmp)
            self.assertTrue(lock.acquire())
            now = time.time()
            with mock.patch.object(core.time, "time", return_value=now - 60):
                self.assertTrue(core.is_switch_lock_active(tmp))
            lock.release()
        self.assertFalse(wt._is_trusted_codex_path(r"C:\Program Files\WindowsApps\OpenAI.Codex_DUMMY\app\unrelated.exe"))
        # Tiny window clamp stays inside [left, right]
        x1, _, x2, _ = wt.compute_badge_geometry((100, 50, 160, 400), 1.0, 90, 26, 148, 6)
        self.assertEqual(x1, 100)
        self.assertEqual(x2, 190)


class TestRefreshOptimization(unittest.TestCase):
    def test_refresh_interval_defaults_and_normalization(self) -> None:
        self.assertEqual(core.DEFAULT_REFRESH_INTERVAL_SEC, 900)
        self.assertEqual(core.DEFAULT_INACTIVE_REFRESH_INTERVAL_SEC, 1800)
        self.assertEqual(core.DEFAULT_PANEL_OPEN_REFRESH_AGE_SEC, 300)
        with tempfile.TemporaryDirectory() as tmp:
            store = core.SlotStore(os.path.join(tmp, "slots"), os.path.join(tmp, "live"))
            cfg = store.get_ui_config()
            self.assertEqual(cfg.refresh_interval_sec, 900)
            self.assertEqual(cfg.inactive_refresh_interval_sec, 1800)

    def test_auto_refresh_throttles_inactive_slots(self) -> None:
        import ast
        import types

        pyw_path = os.path.join(ROOT, "codex_limits.pyw")
        with open(pyw_path, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read())
        cls_node = next(n for n in tree.body if getattr(n, "name", None) == "OverlayController")
        fn_node = next(n for n in cls_node.body if getattr(n, "name", None) == "trigger_refresh")

        created: list[dict] = []

        class FakeWorker:
            def __init__(self, store, codex_exe, generation, only_slot_id=None) -> None:
                self.finishedAll = mock.Mock()
                created.append({"generation": generation, "only_slot_id": only_slot_id})

            def start(self) -> None:
                pass

        fake_time = types.SimpleNamespace(monotonic=lambda: 1000.0)
        scope = {
            "time": fake_time,
            "RefreshWorker": FakeWorker,
            "find_codex_cli_exe": lambda: "dummy.exe",
        }
        mod = ast.Module(
            body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), fn_node],
            type_ignores=[],
        )
        exec(compile(ast.fix_missing_locations(mod), pyw_path, "exec"), scope)
        trigger_refresh = scope["trigger_refresh"]

        store = mock.Mock()
        store.is_recovery_blocked.return_value = False
        store.get_active_slot.return_value = 1
        store.get_slots.return_value = [{"id": 1, "label": "S1"}, {"id": 2, "label": "S2"}]

        ctl = types.SimpleNamespace(
            _shutting_down=False,
            store=store,
            _last_inactive_refresh_ts=None,
            ui_cfg=core.UiConfig(refresh_interval_sec=900, inactive_refresh_interval_sec=1800),
            _refresh_busy=False,
            _switch_busy=False,
            login_workers={},
            _pending_refresh_needed=False,
            _pending_refresh_slot=None,
            codex_exe="dummy.exe",
            statuses={1: core.SlotStatus(1, "S1"), 2: core.SlotStatus(2, "S2")},
            _refresh_generation=0,
            refresh_worker=None,
            _set_footer_note=mock.Mock(),
            _render_state=mock.Mock(),
            _track_thread=mock.Mock(),
            _on_refresh_done=mock.Mock(),
        )

        # 1. First auto-refresh runs full refresh and records timestamp
        trigger_refresh(ctl, auto=True)
        self.assertIsNone(created[-1]["only_slot_id"])
        self.assertEqual(ctl._last_inactive_refresh_ts, 1000.0)

        # 2. Auto-refresh after 15 min (<30 min) refreshes only active slot
        ctl._refresh_busy = False
        fake_time.monotonic = lambda: 1900.0
        trigger_refresh(ctl, auto=True)
        self.assertEqual(created[-1]["only_slot_id"], 1)
        self.assertEqual(ctl._last_inactive_refresh_ts, 1000.0)

        # 3. Auto-refresh after 30 min refreshes all slots again
        ctl._refresh_busy = False
        fake_time.monotonic = lambda: 2800.0
        trigger_refresh(ctl, auto=True)
        self.assertIsNone(created[-1]["only_slot_id"])
        self.assertEqual(ctl._last_inactive_refresh_ts, 2800.0)

        # 4. Manual refresh (auto=False) always refreshes all slots and resets inactive timer
        ctl._refresh_busy = False
        fake_time.monotonic = lambda: 2900.0
        trigger_refresh(ctl, auto=False)
        self.assertIsNone(created[-1]["only_slot_id"])
        self.assertEqual(ctl._last_inactive_refresh_ts, 2900.0)

        # 5. Busy auto-refresh queues active slot only without widening to full refresh
        ctl._refresh_busy = True
        ctl._pending_refresh_needed = False
        ctl._pending_refresh_slot = None
        fake_time.monotonic = lambda: 3000.0
        trigger_refresh(ctl, auto=True)
        self.assertTrue(ctl._pending_refresh_needed)
        self.assertEqual(ctl._pending_refresh_slot, 1)
        self.assertEqual(ctl._last_inactive_refresh_ts, 2900.0)

        # 6. Auto-refresh when no active slot exists returns without spawning worker
        ctl._refresh_busy = False
        store.get_active_slot.return_value = None
        count_before = len(created)
        trigger_refresh(ctl, auto=True)
        self.assertEqual(len(created), count_before)


class TestLocalizationAndSettingsMenu(unittest.TestCase):
    def test_language_normalization_and_persistence(self) -> None:
        self.assertEqual(core.DEFAULT_LANGUAGE, "en")
        self.assertEqual(core.normalize_language("ru"), "ru")
        self.assertEqual(core.normalize_language("EN"), "en")
        self.assertEqual(core.normalize_language("de"), "en")
        self.assertEqual(core.normalize_language(None), "en")
        self.assertEqual(core.normalize_language(""), "en")

        with tempfile.TemporaryDirectory() as tmp:
            slots = os.path.join(tmp, "slots")
            live = os.path.join(tmp, "live")
            store = core.SlotStore(slots, live)
            self.assertEqual(store.get_ui_config().language, "en")

            store.update_language("ru")
            reloaded = core.SlotStore(slots, live)
            self.assertEqual(reloaded.get_ui_config().language, "ru")

            # Invalid value falls back safely to default ("en")
            reloaded.update_language("fr")
            self.assertEqual(reloaded.get_ui_config().language, "en")

            # Existing slots.json without "language" field defaults to "en"
            with open(reloaded.meta_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            raw["ui"].pop("language", None)
            with open(reloaded.meta_path, "w", encoding="utf-8") as f:
                json.dump(raw, f)
            legacy = core.SlotStore(slots, live)
            self.assertEqual(legacy.get_ui_config().language, "en")

    def test_eta_and_backend_message_translation(self) -> None:
        now = 1_700_000_000.0
        self.assertEqual(core.format_reset_eta(int(now - 5), now=now, lang="ru"), "сброс сейчас")
        self.assertEqual(core.format_reset_eta(int(now - 5), now=now, lang="en"), "resets now")
        self.assertEqual(core.format_reset_eta(int(now + 25), now=now, lang="en"), "resets <1m")
        self.assertEqual(core.format_reset_eta(int(now + 900), now=now, lang="en"), "resets in 15m")
        self.assertEqual(core.format_reset_eta(int(now + 7200 + 300), now=now, lang="en"), "resets in 2h 05m")
        self.assertEqual(core.format_reset_eta(int(now + 86400 + 7200), now=now, lang="en"), "resets in 1d 2h")
        self.assertEqual(core.format_reset_eta(int(now + 86400), now=now, lang="ru"), "сброс через 1д")

        self.assertEqual(core.translate_backend_message("Требуется повторный вход", "en"), "Sign-in required")
        self.assertEqual(core.translate_backend_message("Требуется повторный вход", "ru"), "Требуется повторный вход")
        self.assertEqual(
            core.translate_backend_message("Ошибка опроса (TimeoutError)", "en"),
            "Query failed (TimeoutError)",
        )
        self.assertEqual(
            core.translate_backend_message("Поле access_token в файле входа повреждено", "en"),
            "Field access_token in auth file is invalid",
        )
        self.assertEqual(
            core.translate_backend_message("Ошибка переключения (OSError); Ошибка отката (PermissionError)", "en"),
            "Switch failed (OSError); Rollback failed (PermissionError)",
        )
        self.assertEqual(core.translate_backend_message("Custom text", "en"), "Custom text")

    def test_settings_menu_position_and_live_ru_en_ui(self) -> None:
        import importlib.util

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        spec = importlib.util.spec_from_file_location("codex_limits_ui_test", os.path.join(ROOT, "codex_limits.pyw"))
        assert spec and spec.loader
        ui_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ui_mod)

        app = QApplication.instance() or QApplication([])
        panel = ui_mod.LimitsPanel()
        badge = ui_mod.BadgeWindow()
        try:
            # Verify standalone mode_btn is gone and settings_btn sits strictly between refresh_btn and close_btn
            self.assertFalse(hasattr(panel, "mode_btn"))
            hdr_layout = panel.layout().itemAt(0).layout()
            hdr_widgets = [hdr_layout.itemAt(i).widget() for i in range(hdr_layout.count()) if hdr_layout.itemAt(i).widget()]
            self.assertEqual(hdr_widgets[-3:], [panel.refresh_btn, panel.settings_btn, panel.close_btn])
            self.assertEqual(panel.settings_btn.text(), "⋯")

            now = time.time()
            statuses = [
                core.SlotStatus(
                    1, "Codex (основной)", signed_in=True, is_active=True, plan_type="plus",
                    primary=core.LimitWindow(37, 300, int(now + 7200)),
                    secondary=core.LimitWindow(72, 10080, int(now + 172800)),
                ),
                core.SlotStatus(2, "Custom Work", signed_in=False),
                core.SlotStatus(3, "Codex (3)", signed_in=True, error="Ошибка сети при опросе лимитов"),
                core.SlotStatus(4, "Codex (4)", signed_in=False),
                core.SlotStatus(5, "Codex (5)", signed_in=False),
            ]
            summary = core.compute_summary(statuses, display_mode="remaining")

            # Switch to EN
            panel.update_view(statuses, summary, now, refreshing=False, switching=False, display_mode="used", lang="en")
            badge.update_summary({"badge_state": "empty", "signed_count": 0, "free_count": 0, "active_pct": None}, lang="en")
            self.assertEqual(panel.title_lbl.text(), "Codex Limits")
            self.assertIn("updated at ", panel.updated_lbl.text())
            self.assertIn("Shift+drag", panel.footer_lbl.text())
            self.assertEqual(panel.cards[1].title_lbl.text(), "Codex (main)")
            self.assertEqual(panel.cards[1].active_chip.text(), "Active")
            self.assertEqual(panel.cards[1].row_primary.caption_lbl.text(), "5 hours")
            self.assertEqual(panel.cards[1].row_secondary.caption_lbl.text(), "Week")
            self.assertEqual(panel.cards[2].title_lbl.text(), "Custom Work")
            self.assertEqual(panel.cards[2].action_btn.text(), "Sign in")
            self.assertEqual(panel.cards[3].msg_lbl.text(), "Network error reading limits")
            self.assertEqual(badge.height(), ui_mod.BADGE_HEIGHT)
            self.assertGreaterEqual(badge.width(), ui_mod.BADGE_MIN_WIDTH)
            self.assertEqual(badge.display_text, "--")
            self.assertEqual(badge.summary_text, "0 acc")
            self.assertIn("0 acc", badge.toolTip())

            badge.update_summary({"badge_state": "free", "signed_count": 2, "free_count": 2, "active_pct": 100}, lang="en")
            self.assertEqual(badge.display_text, "100%")
            self.assertIn("2/2 · 100%", badge.toolTip())

            menu_en, actions_en = panel._build_settings_menu()
            self.assertIn("Used %", actions_en["used"].text())
            self.assertTrue(actions_en["used"].text().startswith("✓"))
            self.assertFalse(actions_en["remaining"].text().startswith("✓"))
            self.assertTrue(actions_en["en"].text().startswith("✓"))
            menu_en.close()

            # Switch back to RU
            panel.update_view(statuses, summary, now, refreshing=False, switching=False, display_mode="remaining", lang="ru")
            badge.update_summary({"badge_state": "empty", "signed_count": 0, "free_count": 0, "active_pct": None}, lang="ru")
            self.assertEqual(panel.title_lbl.text(), "Лимиты Codex")
            self.assertIn("обновлено в ", panel.updated_lbl.text())
            self.assertEqual(panel.cards[1].title_lbl.text(), "Codex (основной)")
            self.assertEqual(panel.cards[1].active_chip.text(), "Активен")
            self.assertEqual(panel.cards[2].action_btn.text(), "Войти")
            self.assertEqual(badge.summary_text, "0 акк")
            self.assertEqual(badge.display_text, "--")
            self.assertIn("0 акк", badge.toolTip())

            menu_ru, actions_ru = panel._build_settings_menu()
            self.assertIn("Осталось %", actions_ru["remaining"].text())
            self.assertTrue(actions_ru["remaining"].text().startswith("✓"))
            self.assertTrue(actions_ru["ru"].text().startswith("✓"))
            menu_ru.close()
        finally:
            panel.close()
            badge.close()
            app.processEvents()


class TestSwitchReliabilityRegressions(unittest.TestCase):
    def test_switch_lock_touch_retries_transient_oserror_and_respects_owner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock = core.SwitchLock(tmp)
            self.assertTrue(lock.acquire())
            real_write = core._atomic_write_bytes
            calls = {"n": 0}

            def flaky_write(path: str, data: bytes) -> None:
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError("sharing violation")
                real_write(path, data)

            with mock.patch.object(core, "_atomic_write_bytes", side_effect=flaky_write):
                self.assertTrue(lock.touch(retries=5, retry_delay_sec=0.001))
            self.assertEqual(calls["n"], 3)

            # Genuine ownership loss must fail immediately without overwriting the other owner
            with open(lock.path, "w", encoding="utf-8") as f:
                json.dump({"owner": "other", "pid": os.getpid(), "ts": time.time()}, f)
            self.assertFalse(lock.touch(retries=5, retry_delay_sec=0.001))
            with open(lock.path, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["owner"], "other")

    def test_dead_owner_switch_lock_reaped_immediately_in_core(self) -> None:
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            lock_path = os.path.join(tmp, "switch.lock")
            with open(lock_path, "w", encoding="utf-8") as f:
                json.dump({"owner": "live", "pid": os.getpid(), "ts": time.time()}, f)
            self.assertTrue(core.is_switch_lock_active(tmp, ttl_sec=35.0))
            self.assertTrue(os.path.exists(lock_path))

            dead = subprocess.Popen([sys.executable, "-c", "pass"])
            dead_pid = dead.pid
            dead.wait(timeout=5)
            with open(lock_path, "w", encoding="utf-8") as f:
                json.dump({"owner": "dead", "pid": dead_pid, "ts": time.time()}, f)
            self.assertFalse(core.is_switch_lock_active(tmp, ttl_sec=35.0))
            self.assertFalse(os.path.exists(lock_path))

    def test_switch_worker_respawns_codex_if_lock_touch_fails_after_stop(self) -> None:
        import importlib.util

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        spec = importlib.util.spec_from_file_location("codex_limits_sw_test", os.path.join(ROOT, "codex_limits.pyw"))
        assert spec and spec.loader
        ui_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ui_mod)

        with tempfile.TemporaryDirectory() as tmp:
            store = core.SlotStore(os.path.join(tmp, "slots"), os.path.join(tmp, "live"))
            worker = ui_mod.SwitchWorker(store, target_slot_id=2)
            emitted: list[tuple[int, bool, str]] = []
            worker.finishedSwitch.connect(lambda sid, ok, err: emitted.append((sid, ok, err)))

            with (
                mock.patch.object(ui_mod, "find_codex_desktop_exe", return_value=r"C:\fake\ChatGPT.exe"),
                mock.patch.object(ui_mod, "terminate_codex_desktop_processes", return_value=True),
                mock.patch.object(ui_mod.SwitchLock, "acquire", return_value=True),
                mock.patch.object(ui_mod.SwitchLock, "touch", return_value=False),
                mock.patch.object(ui_mod.SwitchLock, "release"),
                mock.patch.object(ui_mod.subprocess, "Popen") as mock_popen,
            ):
                worker.run()

            self.assertEqual(mock_popen.call_count, 1)
            self.assertEqual(mock_popen.call_args.args[0], [r"C:\fake\ChatGPT.exe"])
            self.assertEqual(len(emitted), 1)
            self.assertFalse(emitted[0][1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
