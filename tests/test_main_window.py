"""A főablak viselkedése hibás fájlnál és foglalt kimenetnél."""

from unittest import mock

from app_paths import app_settings
from tests.base import AudioTestCase, spin, wait_until
from tests.fake_mpv import HDMI
from ui import main_window
from ui.radio_panel import saved_layout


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

    def open_radio(self):
        w, m = self.open_window()
        w._set_view("radio")
        return w, m

    def test_layout_switch_is_saved(self) -> None:
        """Rádió: a lista és a kártyák közti váltás megmarad"""
        w, _m = self.open_radio()
        self.assertIs(w.radio_panel.stack.currentWidget(), w.radio_panel.table)
        w.radio_panel.layout_buttons["cards"].click()
        self.assertIs(w.radio_panel.stack.currentWidget(), w.radio_panel.cards)
        self.assertEqual(saved_layout(self.settings), "cards")

    def test_filters(self) -> None:
        """Rádió: a csoport, a címke és a keresés együtt szűr"""
        w, _m = self.open_radio()
        panel = w.radio_panel
        panel.set_category("genre:Klasszikus")
        self.assertEqual(panel.table.topLevelItemCount(), 3)
        self.assertEqual(panel.cards.count(), 3)
        self.assertTrue(panel.sub.text().startswith("3 / 12 állomás"))
        w.search_edit.setText("bartók")
        w._apply_filter()
        self.assertEqual([st.name for st in panel._shown], ["Bartók Rádió"])

    def test_preview_gives_way_to_music(self) -> None:
        """Rádió: a próbaállomás nem indít hangot, és zene indításakor eltűnik a sávról"""
        w, m = self.open_radio()
        w._radio_activated(w.radio_panel.stations[0])
        self.assertEqual(w.np_title.text(), "Kossuth Rádió")
        self.assertTrue(w.seek_slider.isHidden())
        w.next_track()
        self.assertEqual(w.np_title.text(), "Petőfi Rádió")
        self.assertEqual(m.loads, [])
        w.play_tracks([track("stereo.flac")], 0)
        self.assertTrue(wait_until(lambda: m.current_ao))
        self.assertIsNone(w.radio_playing)
        self.assertFalse(w.seek_slider.isHidden())
        self.assertEqual(w.np_title.text(), "stereo.flac")
