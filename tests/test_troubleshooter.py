"""Claude-os hibakereső: válaszfeldolgozás, jogkorlátozás, javítás, ablak (valódi claude nélkül)."""

import json
from unittest import mock

from library import claude_account, troubleshooter as ts
from tests.base import wait_until
from tests.test_main_window import WindowTestCase


def result_json(out: dict, **extra) -> str:
    return json.dumps({"type": "result", "subtype": "success", "is_error": False,
                       "session_id": "s-1", "structured_output": out, **extra})


PROBLEM = {
    "status": "problem", "cause": "A hang a laptop hangszórójára megy.", "details": "pactl szerint…",
    "fix_summary": "Átállítom a kimenetet.", "risk": "alacsony",
    "steps": [{"title": "Alapértelmezett kimenet", "command": "pactl set-default-sink hdmi",
               "root": False, "undo": "pactl set-default-sink speaker"}],
    "vinyl_settings": [{"key": "audio/backend", "value": "auto", "title": "Automatikus kimenet"},
                       {"key": "library/folders", "value": "/", "title": "tilos"}],
}


class LogicTest(WindowTestCase):
    def test_parse_result(self) -> None:
        """A terv kiolvasása; a nem engedett beállításkulcs kimarad"""
        plan = ts.parse_result(result_json(PROBLEM))
        self.assertEqual((plan.status, plan.session_id, plan.risk), ("problem", "s-1", "alacsony"))
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual([s["key"] for s in plan.vinyl_settings], ["audio/backend"])
        self.assertEqual([s["key"] for s in plan.rejected_settings], ["library/folders"])
        self.assertTrue(plan.has_fix)
        self.assertFalse(plan.needs_root)

    def test_parse_errors(self) -> None:
        """Hibás vagy hibát jelző válasz: érthető TroubleshootError"""
        for raw in ("nem json", json.dumps({"is_error": True, "subtype": "error", "result": "x"})):
            with self.assertRaises(ts.TroubleshootError):
                ts.parse_result(raw)
        # structured_output nélkül a result szövegéből is kiolvassa
        plan = ts.parse_result(json.dumps({"subtype": "success", "result": json.dumps(PROBLEM)}))
        self.assertEqual(plan.status, "problem")

    def test_claude_is_read_only(self) -> None:
        """A vizsgálat jogai: dontAsk mód, csak felsorolt olvasó parancsok, saját beállítások nélkül"""
        args = ts.claude_args("/x/claude")
        self.assertEqual(args[args.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(args[args.index("--setting-sources") + 1], "local")
        allowed = args[args.index("--allowedTools") + 1:]
        self.assertNotIn("Bash", allowed, "korlátlan Bash nem lehet")
        self.assertIn("Bash(pactl info)", allowed)
        for bad in ("rm", "sudo", "pactl set", "tee", "apt install", "systemctl --user restart"):
            self.assertFalse(any(a.startswith(f"Bash({bad}") for a in allowed), bad)
        self.assertIn("--resume", ts.claude_args("/x/claude", resume="s-1"))

    def test_collect(self) -> None:
        """Az elküldött adatok: leírás, elemzés, csak a hangbeállítások"""
        self.settings.setValue("audio/backend", "alsa")
        self.settings.setValue("library/folders", "/titkos/mappa")
        with mock.patch.object(ts, "FACT_COMMANDS", ()):
            text = ts.collect(self.settings, "Ítélet: néma", "nem szól a soundbar")
        self.assertIn("nem szól a soundbar", text)
        self.assertIn("Ítélet: néma", text)
        self.assertIn("audio/backend = alsa", text)
        self.assertNotIn("/titkos/mappa", text)

    def test_run_steps_stops_at_failure(self) -> None:
        """Lépések sorban; az első hibánál megáll"""
        steps = [{"title": "a", "command": "echo egy", "root": False, "undo": ""},
                 {"title": "b", "command": "false", "root": False, "undo": ""},
                 {"title": "c", "command": "echo harom", "root": False, "undo": ""}]
        results = ts.run_steps(steps)
        self.assertEqual([(r["title"], r["code"]) for r in results], [("a", 0), ("b", 1)])
        self.assertEqual(results[0]["output"], "egy")

    def test_root_steps_share_one_pkexec(self) -> None:
        """Az egymást követő rootos lépések egy pkexec-hívásban (egy jelszókérés)"""
        calls = []

        def fake_shell(args):
            calls.append(args)
            if args[0] == "pkexec":
                return 0, "@@VINYL-STEP 0\nkesz1\n@@VINYL-RC 0 0\n@@VINYL-STEP 1\nkesz2\n@@VINYL-RC 1 0"
            return 0, "user"

        steps = [{"title": "r1", "command": "apt-get install -y x", "root": True, "undo": ""},
                 {"title": "r2", "command": "systemctl restart y", "root": True, "undo": ""},
                 {"title": "u", "command": "echo z", "root": False, "undo": ""}]
        with mock.patch.object(ts, "_shell", fake_shell), \
                mock.patch.object(ts.shutil, "which", lambda _n: "/usr/bin/pkexec"):
            results = ts.run_steps(steps)
        self.assertEqual([c[0] for c in calls], ["pkexec", "bash"])
        self.assertIn("apt-get install -y x", calls[0][3])
        self.assertEqual([(r["title"], r["output"]) for r in results],
                         [("r1", "kesz1"), ("r2", "kesz2"), ("u", "user")])

    def test_root_denied(self) -> None:
        """Elutasított jelszókérés: megáll, érthető üzenettel"""
        steps = [{"title": "r1", "command": "x", "root": True, "undo": ""},
                 {"title": "u", "command": "echo z", "root": False, "undo": ""}]
        with mock.patch.object(ts, "_shell", lambda args: (126, "")), \
                mock.patch.object(ts.shutil, "which", lambda _n: "/usr/bin/pkexec"):
            results = ts.run_steps(steps)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["code"], 126)
        self.assertIn("rendszergazdai", results[0]["output"])

    def test_apply_settings(self) -> None:
        """A Vinyl beállításai: csak az engedett kulcsok, a régi érték a visszavonáshoz"""
        self.settings.setValue("volume/max", 30)
        results = ts.apply_settings(self.settings, [{"key": "volume/max", "value": "100", "title": "t"},
                                                    {"key": "library/x", "value": "1", "title": "x"}])
        self.assertEqual(self.settings.value("volume/max"), "100")
        self.assertIsNone(self.settings.value("library/x"))
        self.assertEqual(results[0]["undo"], "volume/max = 30")


class WindowFlowTest(WindowTestCase):
    def test_find_ask_fix_verify(self) -> None:
        """Hibakeresés → ok → „Javítsam?” → Igen → lefut → ellenőrzés → Megoldva"""
        w, _m = self.open_window()
        ready = claude_account.Status(command="/x/claude", logged_in=True)
        plan = ts.parse_result(result_json(PROBLEM))
        fixed = ts.parse_result(result_json({**PROBLEM, "status": "ok", "cause": "Most már szól.",
                                             "steps": [], "vinyl_settings": []}))
        ran = []
        applied = []
        with mock.patch.object(claude_account, "check", lambda: ready), \
                mock.patch.object(claude_account, "claude_command", lambda: "/x/claude"), \
                mock.patch.object(ts, "collect", lambda *_a: "adatok"), \
                mock.patch.object(ts, "diagnose", lambda *_a: plan), \
                mock.patch.object(ts, "run_steps", lambda steps, cb=None: ran.extend(steps) or [
                    {**s, "code": 0, "output": ""} for s in steps]), \
                mock.patch.object(ts, "verify", lambda *_a: fixed), \
                mock.patch.object(ts, "save_log", lambda e: None), \
                mock.patch.object(w, "_apply_audio_output", lambda: applied.append(True)):
            w._open_troubleshooter()
            win = w.troubleshooter
            self.addCleanup(win.close)
            win.start()
            self.assertTrue(wait_until(lambda: win.fix_box.isVisible(), 5))
            self.assertIn("laptop hangszórójára", win.verdict.text())
            self.assertIn("pactl set-default-sink hdmi", win.fix_text.text())
            self.assertEqual(ran, [], "jóváhagyás előtt semmi sem fut")
            win.yes_btn.click()
            self.assertTrue(wait_until(lambda: "Megoldva" in win.verdict.text(), 5))
        self.assertEqual([s["command"] for s in ran], ["pactl set-default-sink hdmi"])
        self.assertEqual(self.settings.value("audio/backend"), "auto")
        self.assertEqual(applied, [True], "a módosított Vinyl-beállítás érvénybe lép")
        self.assertFalse(win.fix_box.isVisible())
        self.assertEqual(win.sent_text, "adatok", "az „Elküldött adatok” pontosan ezt mutatja")

    def test_decline_runs_nothing(self) -> None:
        """Nem: semmi sem fut"""
        w, _m = self.open_window()
        ready = claude_account.Status(command="/x/claude", logged_in=True)
        plan = ts.parse_result(result_json(PROBLEM))
        with mock.patch.object(claude_account, "check", lambda: ready), \
                mock.patch.object(claude_account, "claude_command", lambda: "/x/claude"), \
                mock.patch.object(ts, "collect", lambda *_a: "adatok"), \
                mock.patch.object(ts, "diagnose", lambda *_a: plan), \
                mock.patch.object(ts, "run_steps", side_effect=AssertionError("nem futhat")), \
                mock.patch.object(ts, "save_log", lambda e: None):
            w._open_troubleshooter()
            win = w.troubleshooter
            self.addCleanup(win.close)
            win.start()
            self.assertTrue(wait_until(lambda: win.fix_box.isVisible(), 5))
            win.no_btn.click()
        self.assertFalse(win.fix_box.isVisible())
        self.assertIn("Nem javítottam", win.result.text())

    def test_not_logged_in_points_to_settings(self) -> None:
        """Bejelentkezés nélkül a Beállítások → Hibaelhárítás oldalra terel"""
        w, _m = self.open_window()
        w._open_troubleshooter()
        self.assertTrue(any("Claude-bejelentkezés kell" in d for d in self.dialogs))
        self.assertIsNone(w.troubleshooter)
