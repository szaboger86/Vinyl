"""A „Miért nem szól?” panel kiértékelése és a rendszer adatainak feldolgozása."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from player import diagnose
from player.hdmi import hw_paths
from tests.fake_mpv import DEVICES, HDMI

PLAYER = {
    "idle": False, "paused": False, "retrying": False, "safety_pause": False, "error": "", "error_file": "",
    "backend": "alsa", "device": HDMI, "ao": "alsa", "format": "s16", "rate": 48000, "channels": 2,
    "kind": "pcm", "bitstream_off": False, "multi": False, "codec": "FLAC 2.0", "volume": 60, "cap": 100,
    "muted": False, "external": True, "trim": 1.0, "trim_muted": False, "system_db": None,
    "system_pct": None, "norm": "off", "rg_db": 0.0, "eq_db": None, "direct_name": "Citation MB",
    "fallback": False}
SYSTEM_MODE = {"backend": "auto", "device": "auto", "external": False, "direct_name": ""}
CLOSED = {"idle": True, "ao": None, "format": "", "kind": ""}


def stream(app: str, own: bool = False, corked: bool = False, db: float = 0.0) -> dict:
    return {"app": app, "own": own, "sink": 2, "outs": [1], "corked": corked, "muted": False, "pct": 100, "db": db}


def system(app: str = "Vinyl", pid: int = 0, streams=(), running: bool = True, hdmi: bool = True) -> dict:
    def sink(index: int, name: str, hw: str, label: str) -> dict:
        return {"index": index, "name": name, "hw": hw, "label": label, "outs": [1], "running": running,
                "muted": False, "pct": 100, "db": 0.0}
    return {"server": True, "default": "hdmi", "hdmi": [{"name": "Citation MB"}] if hdmi else [],
            "pcms": [{"hw": "hw:Generic,8", "pid": pid or os.getpid(), "app": app, "name": "Citation MB"}],
            "sinks": [sink(1, "hdmi", "hw:Generic,8", "Citation MB"), sink(2, "ee", "", "Easy Effects")],
            "streams": list(streams)}


def report(player=(), bar=(), snapshot=None) -> diagnose.Report:
    return diagnose.analyze({**PLAYER, **dict(player)}, {"connected": True, "level": 12, "muted": False, **dict(bar)},
                            snapshot or system(), DEVICES)


class AnalyzeTest(unittest.TestCase):
    def test_all_good(self) -> None:
        """Panel: rendben lévő hangút"""
        self.assertEqual(report().kind, "ok")

    def test_names_program_holding_hdmi_and_skips_paused_ones(self) -> None:
        """Panel: megnevezi a HDMI-t foglaló programot"""
        r = report(CLOSED, snapshot=system("pipewire", 99, [stream("Google Chrome"), stream("Régi", corked=True)]))
        self.assertIn("Google Chrome", r.headline)
        self.assertNotIn("Régi", r.headline)

    def test_idle_server_is_not_a_blocker_but_busy_one_is(self) -> None:
        """Panel: a tétlen hangrendszer nem akadály, a foglalt igen"""
        self.assertNotIn("más fogja", report(CLOSED, snapshot=system("pipewire", 99, running=False)).headline)
        self.assertIn("épp használja", report(CLOSED, snapshot=system("pipewire", 99)).headline)

    def test_louder_program_masks_vinyl(self) -> None:
        """Panel: jelzi, ha más program elnyomja a Vinylt"""
        snapshot = system("pipewire", 99, [stream("Vinyl", own=True), stream("Google Chrome")])
        r = report({**SYSTEM_MODE, "volume": 29}, snapshot=snapshot)
        self.assertIn("elnyomhatja: Google Chrome", r.headline)
        self.assertIn(("Hová", "Easy Effects → Citation MB"), r.output)
        self.assertEqual(report({**SYSTEM_MODE, "volume": 100}, snapshot=snapshot).kind, "ok")

    def test_muted_and_quiet(self) -> None:
        """Panel: némítás és túl halk hang"""
        self.assertIn("némítva", report({**SYSTEM_MODE, "muted": True}).headline)
        self.assertIn("Vinyl csúszka", report({**SYSTEM_MODE, "volume": 8}).advice)
        self.assertEqual(report(bar={"muted": True}).kind, "bad")

    def test_gains_add_up(self) -> None:
        """Panel: a halkítások összege helyes"""
        r = report({"format": "spdif-ac3", "kind": "encoded", "trim": 0.5, "eq_db": -6.0})
        self.assertAlmostEqual(r.total_db, -24.06, places=1)

    def test_stacked_cuts_are_all_named(self) -> None:
        """Panel: több halkítás összeadódik – mind szerepel a tanácsban (csúszka, rendszerhangerő, EQ)"""
        # a valós eset: AC3 a soundbarra, csúszka 45%, a HDMI-kimenet a Linuxban 39%, EQ-előerősítő −14 dB
        r = report({"format": "spdif-ac3", "kind": "encoded", "external": False, "volume": 45,
                    "system_db": diagnose.percent_db(39), "system_pct": 39, "eq_db": -14.0, "eq_max": 4.0})
        self.assertTrue(r.headline.startswith("Nagyon halk"), r.headline)
        self.assertLess(r.total_db, -55)
        for part in ("Vinyl csúszka (45%)", "A soundbar hangereje a Linuxban (39%)",
                     "Rendszerhangerő követése", "Equalizer előerősítő", "−4,0 dB"):
            self.assertIn(part, r.advice)
        self.assertTrue(any("legerősebb sáv csak +4,0 dB" in n for n in r.notes), r.notes)
        # enyhébb halkításnál nincs figyelmeztetés, és a szükségesnél nem több EQ-halkítás sem jelez
        r = report({"external": False, "volume": 80, "eq_db": -4.0, "eq_max": 4.0})
        self.assertEqual(r.kind, "ok")
        self.assertFalse(any("előerősítője" in n for n in r.notes))

    def test_hushed_between_thresholds(self) -> None:
        """Panel: −30 és −40 dB között „Halk”, a hangerőkorláttal együtt"""
        r = report({**SYSTEM_MODE, "volume": 50, "cap": 50})  # −18 + −18 dB
        self.assertTrue(r.headline.startswith("Halk"), r.headline)
        self.assertIn("Hangerőkorlát", r.advice)

    def test_plays_on_laptop_speaker_while_soundbar_is_connected(self) -> None:
        """Panel: jelzi, ha a hang a laptop hangszórójából szól, miközben a soundbar csatlakozik"""
        snapshot = system("pipewire", 99, [{**stream("Vinyl", own=True), "sink": 3, "outs": [3]}])
        snapshot["sinks"].append({"index": 3, "name": "speaker", "hw": "hw:Generic_1,0",
                                  "label": "Beépített hangszóró", "outs": [3], "running": True,
                                  "muted": False, "pct": 73, "db": diagnose.percent_db(73)})
        snapshot["default"] = "speaker"
        r = report({**SYSTEM_MODE, "volume": 100}, snapshot=snapshot)
        self.assertIn("Beépített hangszóró – nem ezen: Citation MB", r.headline)
        self.assertIn("Beállítások → Audió → Eszköz", r.advice)

    def test_missing_soundbar(self) -> None:
        """Panel: lehúzott vagy kikapcsolt soundbar"""
        self.assertIn("nincs csatlakoztatva", report(snapshot=system(hdmi=False)).headline)


class SnapshotTest(unittest.TestCase):
    """Valós felállás: Chrome → Easy Effects szűrői → HDMI, ékezetes nevű kimenettel."""

    def snapshot(self, links) -> dict:
        volume = {"volume": {"fl": {"value": 65536}}}
        data = {
            "sinks": [{"index": 1, "name": "hdmi", "state": "RUNNING", "description": "x",
                       "properties": {"object.id": "10", "api.alsa.path": "hw:Generic,8"}, **volume},
                      {"index": 2, "name": "ee", "state": "RUNNING", "properties": {"object.id": "20"}, **volume},
                      {"index": 3, "name": "fejhallgato", "state": "SUSPENDED", "description": "(null)",
                       "properties": {"object.id": "30", "api.alsa.path": "hw:Belso"}, **volume}],
            "sink-inputs": [{"index": 5, "client": "7", "sink": 2, "corked": False,
                             "properties": {"object.id": "50", "application.name": "Google Chrome"}, **volume},
                            {"index": 6, "client": "8", "sink": 2, "corked": False,
                             "properties": {"object.id": "60", "application.name": "mpv"}, **volume}],
            "clients": [{"index": 7, "properties": {}},
                        {"index": 8, "properties": {"application.process.id": str(os.getpid())}}]}

        def pactl(*args: str) -> str:
            return "hdmi\n" if args[0] == "get-default-sink" else json.dumps(data[args[-1]])
        pcms = [{"hw": "hw:Generic,8", "pid": 99, "app": "pipewire"}]
        with mock.patch.object(diagnose, "_pactl", pactl), mock.patch.object(diagnose, "_links", lambda: links), \
                mock.patch.object(diagnose, "_held_pcms", lambda _p: [dict(x) for x in pcms]), \
                mock.patch.object(diagnose, "hdmi_sinks", lambda: [{"name": "Citation MB"}]), \
                mock.patch.object(diagnose.shutil, "which", lambda _n: "pactl"):
            self.blocker = diagnose.output_blocker(HDMI, DEVICES)
            return diagnose.system_snapshot(DEVICES)

    def test_follows_filters_to_hdmi(self) -> None:
        """Hangút követése az Easy Effectsen át"""
        s = self.snapshot({50: {20}, 60: {20}, 20: {21}, 21: {22}, 22: {10}})
        self.assertEqual([(x["app"], x["own"], x["outs"]) for x in s["streams"]],
                         [("Google Chrome", False, [1]), ("Vinyl", True, [1])])
        self.assertEqual(self.blocker, "Google Chrome")
        self.assertEqual([x["label"] for x in s["sinks"]], ["Citation MB", "ee", "Fejhallgató"])

    def test_without_links_assumes_default_output(self) -> None:
        """Hangút, ha a kapcsolatok nem kérdezhetők le"""
        self.assertEqual(self.snapshot({})["streams"][0]["outs"], [1])

    def test_link_loop_ends(self) -> None:
        """Hangút: a körbe kötött szűrők nem akasztják meg"""
        self.assertEqual(diagnose._reachable({1: {2}, 2: {1, 3}}, 1), {1, 2, 3})


class NamesTest(unittest.TestCase):
    def test_script_is_named_after_its_folder(self) -> None:
        """Programok valódi neve"""
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "zenegep" / "main.py"
            script.parent.mkdir()
            script.write_text("print('kész', flush=True); input()")
            proc = subprocess.Popen([sys.executable, str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                proc.stdout.readline()
                self.assertEqual(diagnose.process_name(proc.pid), "zenegep")
            finally:
                proc.communicate(b"\n", timeout=5)

    def test_hidden_accented_name(self) -> None:
        """Ékezetes programnevek"""
        self.assertEqual(diagnose._display_name({"application.name": "(null)", "node.name": "Zene"}), "Zene")

    def test_hdmi_device_matched_by_connected_name(self) -> None:
        """HDMI-eszköz felismerése a készülék nevéről"""
        self.assertEqual(hw_paths(HDMI, DEVICES), {"hw:Generic,8"})
