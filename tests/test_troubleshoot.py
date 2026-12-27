"""Beállítások → Hibaelhárítás: a Claude-fiók állapota (a valódi claude parancs nélkül)."""

import json
from unittest import mock

from library import claude_account
from tests.base import wait_until
from tests.test_main_window import WindowTestCase


def fake_run(status: dict | None):
    def run(args, timeout=8):
        if args[1:] == ["--version"]:
            return 0, "2.1.337 (Claude Code)\n"
        if args[1:] == ["auth", "status"]:
            return (0, json.dumps(status)) if status is not None else (1, "unknown command")
        return 0, ""
    return run


class AccountTest(WindowTestCase):
    def test_status_parsing(self) -> None:
        """claude auth status: előfizetés, e-mail; ismeretlen válasznál nem tilt le"""
        with mock.patch.object(claude_account, "claude_command", lambda: "/x/claude"), \
                mock.patch.object(claude_account, "_run", fake_run(
                    {"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "max",
                     "email": "a@b.hu"})):
            st = self._real_check()
        self.assertTrue(st.ready)
        self.assertEqual(st.version, "2.1.337")
        self.assertEqual(st.summary(), "✓ Bejelentkezve – Max előfizetés (a@b.hu)")
        with mock.patch.object(claude_account, "claude_command", lambda: "/x/claude"), \
                mock.patch.object(claude_account, "_run", fake_run(None)):
            st = self._real_check()
        self.assertTrue(st.unknown and st.ready)
        with mock.patch.object(claude_account, "claude_command", lambda: None):
            st = self._real_check()
        self.assertFalse(st.installed or st.ready)
        self.assertIn("nincs telepítve", st.summary())

    def _real_check(self):
        return self._check()

    def setUp(self) -> None:
        self._check = claude_account.check  # a valódi, mielőtt az alaposztály lecseréli
        super().setUp()

    def test_settings_page(self) -> None:
        """A Hibaelhárítás oldal: állapot és gombok a fiók szerint"""
        from ui.settings_dialog import SettingsDialog
        w, _m = self.open_window()
        logged = claude_account.Status(command="/x/claude", version="2.1", logged_in=True,
                                       subscription="pro")
        with mock.patch.object(claude_account, "check", lambda: logged):
            dialog = SettingsDialog(self.settings, False, w, page="Hibaelhárítás")
            self.addCleanup(dialog.deleteLater)
            panel = dialog.troubleshoot_panel
            self.assertTrue(wait_until(lambda: panel.status is logged))
        self.assertIn("Pro előfizetés", panel.status_lbl.text())
        self.assertTrue(panel.logout_btn.isEnabled())
        self.assertEqual(panel.setup_btn.text(), "Újra bejelentkezés…")
        with mock.patch.object(claude_account, "check", lambda: claude_account.Status()):
            panel.refresh()
            self.assertTrue(wait_until(lambda: panel.status is not logged))
        self.assertFalse(panel.logout_btn.isEnabled())
        self.assertEqual(panel.setup_btn.text(), "Telepítés és bejelentkezés…")
