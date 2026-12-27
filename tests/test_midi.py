"""MIDI és RMI: elemzés, RMI-burok, hanggá alakítás, lejátszás, zenetár, médiainfó."""

import json
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QMenu, QMessageBox

from library import mediainfo, midi, midi_status, midi_synth, scanner
from player.spectrum import SpectrumAnalyzer
from tests.base import APP, AudioTestCase, spin, wait_until
from tests.test_main_window import WindowTestCase, track


def _vlq(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append(0x80 | (n & 0x7F))
        n >>= 7
    return bytes(reversed(out))


def smf() -> bytes:
    """Egysávos MIDI: 120 BPM, zongora, egy kétnegyedes hang (= 1 mp), running status-szal."""
    events = (
        b"\x00\xff\x03\x05Teszt"                 # sáv neve
        + b"\x00\xff\x51\x03\x07\xa1\x20"         # tempó: 500 000 µs / negyed
        + b"\x00\xff\x58\x04\x03\x02\x18\x08"     # 3/4
        + b"\x00\xc0\x00"                         # 1. csatorna: Acoustic Grand Piano
        + b"\x00\x90\x3c\x64"                     # hang be
        + _vlq(960) + b"\x3c\x00"                 # running status: hang ki (velocity 0)
        + b"\x00\xff\x2f\x00"                     # sáv vége
    )
    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, 480)
    return header + b"MTrk" + struct.pack(">I", len(events)) + events


def chunk(cid: bytes, body: bytes) -> bytes:
    return cid + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")


def rmi(data: bytes) -> bytes:
    info = b"INFO" + chunk(b"INAM", "Hegyi dal\0".encode()) + chunk(b"IART", "Szerző\0".encode())
    body = b"RMID" + chunk(b"data", data) + chunk(b"LIST", info)
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ParseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.mid = self.dir / "dal.mid"
        self.mid.write_bytes(smf())
        self.rmi = self.dir / "Album" / "dal.rmi"
        self.rmi.parent.mkdir()
        self.rmi.write_bytes(rmi(smf()))

    def test_parse_smf(self) -> None:
        """MIDI elemzése: hossz, tempó, ütem, hangszer, hangok"""
        info = midi.parse(str(self.mid))
        self.assertEqual((info.kind, info.format, info.tracks), ("MIDI", 0, 1))
        self.assertAlmostEqual(info.duration, 1.0, places=3)
        self.assertEqual(info.tempos, [120.0])
        self.assertEqual(info.time_signatures, ["3/4"])
        self.assertEqual(info.track_names, ["Teszt"])
        self.assertEqual(info.instruments, {1: ["Acoustic Grand Piano"]})
        self.assertEqual((info.notes, info.channels), (1, [1]))

    def test_split_rmi(self) -> None:
        """RMI-burok: a MIDI-adat és az INFO-mezők kibontása"""
        data, info, dls = midi.split_rmi(rmi(smf()))
        self.assertEqual(data, smf())
        self.assertEqual(info, {"INAM": "Hegyi dal", "IART": "Szerző"})
        self.assertFalse(dls)
        self.assertEqual(midi.split_rmi(smf()), (smf(), {}, False))

    def test_parse_rmi(self) -> None:
        """RMI elemzése: cím és előadó az INFO-ból"""
        info = midi.parse(str(self.rmi))
        self.assertEqual((info.kind, info.title, info.artist), ("RMI", "Hegyi dal", "Szerző"))
        self.assertAlmostEqual(info.duration, 1.0, places=3)

    def test_bad_file(self) -> None:
        """Hibás MIDI: MidiError"""
        bad = self.dir / "rossz.mid"
        bad.write_bytes(b"nem midi")
        with self.assertRaises(midi.MidiError):
            midi.parse(str(bad))

    def test_scanner_tags(self) -> None:
        """Zenetár: a MIDI is hangfájl, cím az RMI-ből, album a mappa neve"""
        self.assertIn(".rmi", scanner.AUDIO_EXTENSIONS)
        tags = scanner.read_tags(self.rmi)
        self.assertEqual((tags["title"], tags["artist"], tags["album"], tags["format"]),
                         ("Hegyi dal", "Szerző", "Album", "RMI"))
        self.assertAlmostEqual(tags["duration"], 1.0, places=3)
        self.assertEqual(scanner.read_tags(self.mid)["title"], "dal")

    def test_mediainfo_sections(self) -> None:
        """Médiainfó MIDI-hez: fájl, MIDI, hangszerek, RMI INFO"""
        sections = mediainfo.describe(str(self.rmi))
        titles = [s.title for s in sections]
        for title in ("Fájl", "MIDI", "Lejátszás"):
            self.assertIn(title, titles)
        text = mediainfo.as_text(str(self.rmi), sections)
        for needle in ("Acoustic Grand Piano", "Hegyi dal", "120"):
            self.assertIn(needle, text)

    def test_tempo_map(self) -> None:
        """Tempótérkép: tempóváltás után is jó a mp → tick átszámítás"""
        events = (b"\x00\x90\x3c\x64" + _vlq(480) + b"\xff\x51\x03\x0f\x42\x40"  # 0,5 mp után 60 BPM
                  + _vlq(960) + b"\x80\x3c\x00\x00\xff\x2f\x00")
        path = self.dir / "tempo.mid"
        path.write_bytes(b"MThd" + struct.pack(">IHHH", 6, 0, 1, 480) + b"MTrk" + struct.pack(">I", len(events)) + events)
        info = midi.parse(str(path))
        self.assertEqual((info.ppq, info.tempo_map), (480, [(0, 0.0, 500000), (480, 0.5, 1000000)]))
        stream = midi_synth.MidiStream.__new__(midi_synth.MidiStream)
        stream._ppq, stream._tempo_map = info.ppq, info.tempo_map
        self.assertEqual([stream._tick(t) for t in (0.25, 0.5, 1.5)], [240, 480, 960])

    def test_uri_roundtrip(self) -> None:
        """Az élő hang címe: ékezetes és nem UTF-8 fájlnév is megmarad, minden megnyitás új nevet kap"""
        for path in ("/z/Hegyi & dal?.mid", "/z/r\udce9gi.mid"):
            uri = midi_synth._uri(path, "/f/á.sf2", 0.7)
            self.assertEqual(midi_synth._parse_uri(uri), (path, "/f/á.sf2", 0.7))
            self.assertNotEqual(midi_synth.reopen(uri), uri)
            self.assertEqual(midi_synth._parse_uri(midi_synth.reopen(uri))[0], path)
        self.assertEqual(midi_synth.reopen("/z/dal.flac"), "/z/dal.flac")

    def test_without_fluidsynth(self) -> None:
        """FluidSynth nélkül érthető hibaüzenet"""
        with mock.patch.object(midi_synth, "_load_lib", lambda: None):
            with self.assertRaisesRegex(midi.MidiError, "FluidSynth"):
                midi_synth.prepare(str(self.mid))


@unittest.skipUnless(midi_synth.available() and midi.resolve_soundfont(""), "nincs FluidSynth vagy hangkészlet")
class LiveSynthTest(unittest.TestCase):
    """A valódi FluidSynth-szel, de hangeszköz nélkül."""

    def setUp(self) -> None:
        self.path = Path(tempfile.mkdtemp()) / "dal.rmi"
        self.path.write_bytes(rmi(smf()))
        self.addCleanup(midi_synth.release)

    @staticmethod
    def peak(data: bytes) -> int:
        return max(map(abs, struct.unpack(f"<{len(data) // 2}h", data)))

    def test_stream_is_seekable_wav(self) -> None:
        """Élő MIDI: tekerhető WAV-nak látszik, a hang a dal végén elhal"""
        stream = midi_synth.open_uri(midi_synth.prepare(str(self.path)))
        self.addCleanup(stream.close)
        self.assertEqual(stream.size, 44 + 3 * midi_synth.RATE * 4)
        self.assertEqual(stream.read(4096)[:4], b"RIFF")
        self.assertGreater(self.peak(stream.read(16384)), 500)
        stream.seek(stream.size)
        self.assertEqual(stream.read(4096), b"")
        stream.seek(44)  # a végéről vissza az elejére
        self.assertGreater(self.peak(stream.read(16384)), 500)

    def test_bad_soundfont(self) -> None:
        """Hibás hangszerkészlet: MidiError"""
        bad = self.path.with_name("rossz.sf2")
        bad.write_bytes(b"x" * 100)
        with self.assertRaisesRegex(midi.MidiError, "rossz.sf2"):
            midi_synth.prepare(str(self.path), str(bad))

    def test_analyzer_gets_sound(self) -> None:
        """Vizualizáció MIDI-nél: van spektrum és hullámforma"""
        analyzer = SpectrumAnalyzer()
        self.addCleanup(analyzer.shutdown)
        analyzer.load(midi_synth.prepare(str(self.path)))
        self.assertTrue(wait_until(lambda: analyzer._done))
        self.assertGreater(float(analyzer.frame(0.5, 32).max()), 0.3)
        self.assertIsNotNone(analyzer.overview(50, 3.0))
        self.assertEqual(midi_synth.playing(), "", "a vizualizáció nem számít lejátszásnak")
        stream = midi_synth.open_playback(midi_synth.prepare(str(self.path)))
        self.assertEqual(midi_synth.playing(), str(self.path))
        stream.close()
        self.assertEqual(midi_synth.playing(), "")
        analyzer.clear()
        self.assertIsNone(analyzer.frame(0.5, 32))


class EngineMidiTest(AudioTestCase):
    def test_midi_is_prepared_then_played(self) -> None:
        """MIDI lejátszása: előkészítés, majd az élő hang szól"""
        p, m = self.make_player()
        p.set_midi("/x/font.sf2", 0.7)
        with mock.patch.object(midi_synth, "prepare", lambda path, font, gain: "stereo.flac") as _r:
            p.play("dal.mid")
            self.assertTrue(wait_until(lambda: m.current_ao))
        self.assertEqual(m.loads[-1][0], "stereo.flac")
        self.assertNotIn(("output_status", "MIDI előkészítése…"), self.log, "gyors előkészítést nem ír ki")

    def test_slow_prepare_shows_status(self) -> None:
        """Lassú készletbetöltésnél felirat jelenik meg, majd eltűnik"""
        p, m = self.make_player()

        def slow(*_a):
            time.sleep(0.15)
            return "stereo.flac"

        p._midi_busy.setInterval(20)
        with mock.patch.object(midi_synth, "prepare", slow):
            p.play("dal.mid")
            self.assertTrue(wait_until(lambda: m.current_ao))
        texts = [entry[1] for entry in self.log if entry[0] == "output_status"]
        self.assertEqual(texts[:2], ["MIDI előkészítése…", ""])

    def test_stale_render_is_ignored(self) -> None:
        """Ha közben másik szám indult, a késve elkészült MIDI nem szól bele"""
        p, m = self.make_player()
        release = threading.Event()

        def slow(*_a):
            release.wait(2)
            return "stereo.flac"

        with mock.patch.object(midi_synth, "prepare", slow):
            p.play("dal.mid")
            p.play("masik.mp3")
            self.assertTrue(wait_until(lambda: m.current_ao))
            release.set()
            spin(150)
        self.assertEqual([path for path, _s in m.loads], ["masik.mp3"])

    def test_render_error_reports_failure(self) -> None:
        """Előkészítési hiba: failed jelzés az üzenettel"""
        p, _m = self.make_player()

        def broken(*_a):
            raise midi.MidiError("A MIDI nem alakítható hanggá.")

        with mock.patch.object(midi_synth, "prepare", broken):
            p.play("dal.mid")
            self.assertTrue(wait_until(lambda: "failed" in self.names()))
        self.assertIn(("failed", "A MIDI nem alakítható hanggá.", True), self.log)


    def test_switch_soundfont_while_playing(self) -> None:
        """Hangszerkészlet-váltás szóló MIDI-nél: ugyanonnan folytatja, a szünet is megmarad"""
        p, m = self.make_player()
        sounds = {"": "stereo.flac", "/b.sf2": "masik.mp3"}
        with mock.patch.object(midi_synth, "prepare", lambda _path, font, _gain: sounds[font]):
            self.start(p, "dal.mid")
            m.time_pos = 42.0
            p.toggle_pause()
            p.set_midi("/b.sf2", 1.0)
            self.assertTrue(wait_until(lambda: len(m.loads) == 2 and m.current_ao))
            self.assertEqual(m.loads[-1], ("masik.mp3", 42.0))
            self.assertTrue(m.pause)
            p.set_midi("/b.sf2", 1.0)  # ugyanaz: nem tölti újra
            p.play("stereo.flac")
            p.set_midi("", 1.0)        # nem MIDI szól: nem nyúl hozzá
            spin(100)
        self.assertEqual(len(m.loads), 3)

    def test_failed_switch_keeps_playing(self) -> None:
        """Sikertelen hangszerkészlet-váltásnál a régi hang szól tovább"""
        p, m = self.make_player()
        errors = []
        p.midi_switch_failed.connect(errors.append)

        def render(_path, font, _gain):
            if font:
                raise midi.MidiError("rossz készlet")
            return "stereo.flac"

        with mock.patch.object(midi_synth, "prepare", render):
            self.start(p, "dal.mid")
            p.set_midi("/rossz.sf2", 1.0)
            self.assertTrue(wait_until(lambda: errors))
        self.assertEqual(errors, ["rossz készlet"])
        self.assertTrue(p.is_playing)
        self.assertNotIn("failed", self.names())


SEQ = """Client info
  cur  clients : 4
Client   0 : "System" [Kernel Legacy]
  Port   0 : "Timer" (Rwe-) [In/Out]
Client 128 : "FLUID Synth (4321)" [User Legacy]
  Port   0 : "Synth input port (4321:0)" (-We-) [Out]
    Connected From: 0:1, 129:1, 129:2[real:0]
Client 129 : "WINE midi driver" [User Legacy]
  Port   1 : "WINE ALSA Output" (R---) [In]
    Connecting To: 128:0
"""


class MidiStatusTest(unittest.TestCase):
    def test_connected_programs(self) -> None:
        """MIDI-szolgáltatás: ki kapcsolódik a FluidSynth-hez, és ki használ mást"""
        wine = "Wine-os program, pl. játék (WINE midi driver)"
        self.assertEqual(midi_status.parse_connections(SEQ), ({4321: [wine]}, []))
        alone = SEQ.replace(", 129:1, 129:2[real:0]", "")
        self.assertEqual(midi_status.parse_connections(alone), ({4321: []}, [wine]))

    def test_describe(self) -> None:
        """MIDI-állapot szövege: nem fut, a Vinyl játszik, játék használja, a launchernél futva maradt"""
        def text(**kw) -> str:
            return " ".join(t for _l, t in midi_status.describe(midi_status.Status(True, True, **kw)))

        def synth(users, audio=True):
            return [midi_status.Synth(1, midi_status.LAUNCHER, users, audio)]

        nobody = "egyetlen program sem használ MIDI-t"
        stopped = text(masked=True)
        self.assertIn("nem fut (le van tiltva). Ettől a Vinyl még tud lejátszani MIDI-fájlt.", stopped)
        self.assertIn(nobody, stopped)
        own = text(playing="dal.mid")
        self.assertIn("A Vinyl most MIDI-t játszik: dal.mid", own)
        self.assertNotIn(nobody, own)
        used = text(synths=synth(["WINE midi driver"]), game=True)
        self.assertIn("A szolgáltatást használja: WINE midi driver", used)
        self.assertNotIn(nobody, used)
        self.assertIn("játékhoz fut", text(synths=synth([]), game=True))
        self.assertIn("futva maradt", text(synths=synth([])))
        self.assertIn("nincs hangkimenete", text(synths=synth([], False)))
        self.assertIn("nem kapcsolódik a szolgáltatáshoz: Rosegarden", text(others=["Rosegarden"]))

    def test_restart_respects_mask(self) -> None:
        """Indítás: letiltott szolgáltatásnál saját példány indul, a letiltás megmarad"""
        commands, own = [], []

        def fake_run(*cmd):
            commands.append(cmd)
            return "masked" if "is-enabled" in cmd else "[Unit]"

        with mock.patch.object(midi_status, "_run", fake_run), \
                mock.patch.object(midi_status, "_running", lambda: []), \
                mock.patch.object(midi_status, "_start_own", lambda *a: own.append(a)):
            midi_status.restart("/f/a.sf2", 0.8)
        self.assertEqual(own, [("/f/a.sf2", 0.8)])
        self.assertFalse([c for c in commands if "unmask" in c or "enable" in c or "restart" in c])


class WindowMidiTest(WindowTestCase):
    def test_quick_switch_menu(self) -> None:
        """Gyors váltás: csak a kipipált készletek a menüben; a gomb csak MIDI-nél látszik"""
        folder = Path(tempfile.mkdtemp())
        a, b, c = (str(folder / n) for n in ("a.sf2", "b.sf2", "c.sf2"))
        for path in (a, b, c):
            Path(path).write_bytes(b"x")
        self.settings.setValue("midi/soundfonts", json.dumps([a, b]))
        self.settings.setValue("midi/soundfont", c)  # nincs kipipálva: az első kipipált szól helyette
        w, m = self.open_window()
        self.assertEqual(w.player._midi_opts[0], a)
        menu = QMenu()
        w._fill_midi_menu(menu)
        self.assertEqual([x.text() for x in menu.actions() if x.isCheckable()], ["a", "b"])
        sounds = {a: "stereo.flac", b: "masik.mp3"}
        with mock.patch.object(midi_synth, "prepare", lambda _path, font, _gain: sounds[font]):
            w.play_tracks([track("dal.mid"), track("stereo.flac")], 0)
            self.assertTrue(wait_until(lambda: m.current_ao))
            self.assertFalse(w.midi_button.isHidden())
            next(x for x in menu.actions() if x.text() == "b").trigger()
            self.assertTrue(wait_until(lambda: m.path == "masik.mp3" and m.current_ao))
        self.assertEqual(w.midi_button.text(), "MIDI: b")
        self.assertEqual(self.settings.value("midi/soundfont"), b)
        w._play_index(1)
        self.assertTrue(w.midi_button.isHidden())

    def test_midi_tab(self) -> None:
        """Beállítások → Audió → MIDI: közvetlenül megnyitható, az állapot megjelenik"""
        from ui.settings_dialog import SettingsDialog
        dialog = SettingsDialog(self.settings, False, page="Audió/MIDI")
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.assertEqual(dialog.nav.currentItem().text(), "Audió")
        self.assertEqual(dialog.audio_tabs.tabText(dialog.audio_tabs.currentIndex()), "MIDI")
        panel = dialog.midi_panel
        self.assertTrue(wait_until(lambda: "●" in panel.status_lbl.text()))
        calls = []
        with mock.patch.object(midi_status, "restart", lambda *a: calls.append(a)):
            panel._show_status(midi_status.Status(True, True))
            self.assertEqual(panel.service_btn.text(), "Szolgáltatás indítása")
            panel.service_btn.click()
            self.assertFalse(panel.service_btn.isEnabled())
            self.assertTrue(wait_until(panel.service_btn.isEnabled))
            self.assertEqual(len(calls), 1)
            busy = midi_status.Status(True, True, [midi_status.Synth(1, "x", ["Játék"], True)])
            panel._show_status(busy)
            self.assertEqual(panel.service_btn.text(), "Szolgáltatás újraindítása")
            with mock.patch.object(QMessageBox, "question", lambda *_a: QMessageBox.No):
                panel.service_btn.click()  # használat közben rákérdez; nemre nem nyúl hozzá
            self.assertEqual(len(calls), 1)
        dialog.hide()

    def test_media_info_window(self) -> None:
        """Eszközök → Médiainfó: külön ablak, a háttérben beolvasott adatokkal"""
        path = Path(tempfile.mkdtemp()) / "dal.mid"
        path.write_bytes(smf())
        w, _m = self.open_window()
        w._open_media_info(str(path))
        dialogs = [d for d in APP.topLevelWidgets() if type(d).__name__ == "MediaInfoDialog"]
        self.assertEqual(len(dialogs), 1)
        dialog = dialogs[0]
        self.addCleanup(dialog.close)
        self.assertTrue(wait_until(lambda: dialog.copy_btn.isEnabled()))
        self.assertIn("Acoustic Grand Piano", dialog.content.text())
        dialog._copy()
        self.assertIn("dal.mid", APP.clipboard().text())

    def test_midi_settings_saved_and_applied(self) -> None:
        """Beállítások: a hangszerkészlet és az erősítés mentése, átadása a lejátszónak"""
        from ui.settings_dialog import SettingsDialog
        font = Path(tempfile.mkdtemp()) / "sajat.sf2"
        font.write_bytes(b"x")
        w, _m = self.open_window()
        dialog = SettingsDialog(self.settings, False, w)
        self.addCleanup(dialog.deleteLater)
        dialog.midi_panel.add_font(str(font))
        dialog.midi_panel.gain_sp.setValue(0.6)
        dialog.accept()
        self.assertEqual(self.settings.value("midi/soundfont"), str(font))
        self.assertAlmostEqual(self.settings.value("midi/gain", type=float), 0.6)
        w._apply_volume_settings()
        self.assertEqual(w.player._midi_opts, (str(font), 0.6))


if __name__ == "__main__":
    unittest.main()
