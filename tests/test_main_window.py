"""A főablak viselkedése hibás fájlnál és foglalt kimenetnél."""

from unittest import mock

from app_paths import app_settings
from tests.base import AudioTestCase, spin, wait_until
from tests.fake_mpv import HDMI
from ui import main_window


def track(name: str) -> dict:
    return {"path": name, "title": name, "artist": "Előadó", "album": "Album", "duration": 200}


class MainWindowTest(AudioTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.dialogs: list[str] = []
        for patcher in (
            mock.patch.object(main_window, "SKIP_FAILED_DELAY", 20),
            mock.patch.object(main_window, "pipewire_hdmi_name", lambda *_a: None),
            mock.patch.object(main_window, "output_blocker", lambda *_a: "Google Chrome"),
            mock.patch.object(main_window, "SpectrumAnalyzer", None),
            mock.patch.object(main_window.QMessageBox, "exec", lambda box: self.dialogs.append(box.text())),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings = app_settings()
        self.settings.clear()
        for key in ("options/web_info", "options/notify_track", "audio/soundbar_ask"):
            self.settings.setValue(key, False)

    def open_window(self):
        window = main_window.MainWindow()
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.player.shutdown)
        self.addCleanup(window.hide)
        return window, window.player._mpv

    def test_bad_files_are_skipped(self) -> None:
        """Hibás fájlok átugrása"""
        w, m = self.open_window()
        w.play_tracks([track("rossz1"), track("rossz2"), track("stereo.flac")], 0)
        self.assertTrue(wait_until(lambda: m.current_ao))
        self.assertEqual(w.queue_index, 2)

    def test_visualizer_without_analyzer(self) -> None:
        """Vizualizáció spektrumelemző nélkül"""
        w, _m = self.open_window()
        self.assertEqual(w.viz_source.eq_delta(8), [0.0] * 8)

    def test_switch_off_stops_at_bad_file(self) -> None:
        """Kikapcsolt átugrásnál megáll a hibás számnál"""
        self.settings.setValue("options/skip_failed", False)
        w, m = self.open_window()
        w.play_tracks([track("rossz1"), track("stereo.flac")], 0)
        spin(200)
        self.assertEqual((w.queue_index, m.current_ao), (0, None))

    def test_all_bad_with_repeat_ends(self) -> None:
        """Csupa hibás lista ismétléssel sem végtelen"""
        w, m = self.open_window()
        w._set_repeat(True)
        w.play_tracks([track("rossz1"), track("rossz2")], 0)
        spin(300)
        self.assertEqual(len(m.loads), 2)

    def test_busy_output_shows_toast_then_dialog_without_skipping(self) -> None:
        """Foglalt kimenet: toast, majd hibaablak"""
        self.settings.setValue("audio/backend", "alsa")
        self.settings.setValue("audio/device", HDMI)
        w, m = self.open_window()
        m.busy.add(HDMI)
        w.play_tracks([track("stereo.flac"), track("masik.mp3")], 0)
        self.assertTrue(wait_until(w.output_toast.isVisible))
        self.assertIn("Google Chrome", w.output_toast._text.text())
        self.assertTrue(wait_until(lambda: self.dialogs))
        self.assertIn("Google Chrome", self.dialogs[0])
        self.assertEqual({path for path, _start in m.loads}, {"stereo.flac"})
