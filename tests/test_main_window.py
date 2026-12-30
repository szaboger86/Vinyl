"""A főablak viselkedése hibás fájlnál és foglalt kimenetnél."""

from unittest import mock

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent

from app_paths import app_settings
from library import claude_account
from library.radio import Station
from player import engine
from tests.base import APP, AudioTestCase, spin, wait_until
from tests.fake_mpv import HDMI
from ui import main_window
from ui.radio_panel import saved_layout


def track(name: str) -> dict:
    return {"path": name, "title": name, "artist": "Előadó", "album": "Album", "duration": 200}


class WindowTestCase(AudioTestCase):
    """Közös alap a főablak tesztjeihez: utánzott mpv, csendes párbeszédablakok, tiszta beállítások."""

    def setUp(self) -> None:
        super().setUp()
        self.dialogs: list[str] = []
        for patcher in (
            mock.patch.object(main_window, "SKIP_FAILED_DELAY", 20),
            mock.patch.object(main_window, "pipewire_hdmi_name", lambda *_a: None),
            mock.patch.object(main_window, "output_blocker", lambda *_a: "Google Chrome"),
            mock.patch.object(main_window, "SpectrumAnalyzer", None),
            mock.patch.object(main_window, "Mpris", None),  # az asztal ne lássa a teszteket lejátszónak
            mock.patch.object(main_window.QMessageBox, "exec", lambda box: self.dialogs.append(box.text())),
            # a Beállítások Hibaelhárítás oldala ne a gép valódi Claude Code-ját kérdezze
            mock.patch.object(claude_account, "check", lambda: claude_account.Status()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings = app_settings()
        self.settings.clear()
        for key in ("options/web_info", "options/notify_track", "notify/pause", "notify/resume",
                    "audio/soundbar_ask"):
            self.settings.setValue(key, False)

    def open_window(self):
        window = main_window.MainWindow()
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.player.shutdown)
        self.addCleanup(window.hide)
        return window, window.player._mpv


class MainWindowTest(WindowTestCase):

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
        self.assertEqual(panel.table.topLevelItemCount(), 2)
        self.assertEqual(panel.cards.count(), 2)
        self.assertTrue(panel.sub.text().startswith("2 / 15 állomás"))
        w.search_edit.setText("bartók")
        w._apply_filter()
        self.assertEqual([st.name for st in panel._shown], ["Bartók Rádió"])

    def radio_with_fake_urls(self):
        w, m = self.open_radio()
        for st in w.radio_panel.stations:
            st.url = "http://masik"
        w.radio_panel.stations[0].url = "http://adas"
        return w, m

    def test_radio_plays_stops_and_steps(self) -> None:
        """Rádió: indítás, „most szól”, leállítás, folytatás, léptetés"""
        w, m = self.radio_with_fake_urls()
        kossuth, petofi = w.radio_panel.stations[:2]
        w._radio_activated(kossuth)
        self.assertEqual(w.live_label.text(), "KAPCSOLÓDÁS…")
        self.assertTrue(wait_until(lambda: m.current_ao))
        self.assertIn("ÉLŐ ADÁS", w.live_label.text())
        self.assertTrue(w.seek_slider.isHidden())
        m.metadata = {"icy-title": "EDDA - Elhagyom a várost"}
        self.assertEqual(w.np_artist.text(), "EDDA – Elhagyom a várost")
        self.assertIn("EDDA – Elhagyom a várost\nKossuth Rádió", w.radio_side.songs.item(0).text())
        w.toggle_play()
        self.assertTrue(m.idle_active)
        self.assertEqual((w.play_btn.text(), kossuth.now), ("▶", ""))
        w.toggle_play()
        self.assertTrue(wait_until(lambda: m.current_ao))
        self.assertEqual(w.play_btn.text(), "⏸")
        w.next_track()
        self.assertIs(w.radio_playing, petofi)
        self.assertEqual([url for url, _start in m.loads], ["http://adas", "http://adas", "http://masik"])

    def test_radio_and_music_replace_each_other(self) -> None:
        """Rádió: a zene és az adás leváltja egymást, a lejátszási lista megmarad"""
        w, m = self.radio_with_fake_urls()
        w.play_tracks([track("stereo.flac"), track("masik.mp3")], 0)
        self.assertTrue(wait_until(lambda: m.current_ao))
        w._radio_activated(w.radio_panel.stations[0])
        self.assertTrue(wait_until(lambda: m.path == "http://adas" and m.current_ao))
        self.assertEqual((len(w.queue), w.queue_index), (2, 0))
        self.assertIn("Online rádiónál", w.visualizer.toolTip())
        w._play_index(1)
        self.assertTrue(wait_until(lambda: m.path == "masik.mp3" and m.current_ao))
        self.assertIsNone(w.radio_playing)
        self.assertFalse(w.player.is_live)
        self.assertFalse(w.seek_slider.isHidden())
        self.assertNotIn("Online rádiónál", w.visualizer.toolTip())
        self.assertEqual(w.np_title.text(), "masik.mp3")

    def test_dead_station_does_not_start_the_queue(self) -> None:
        """Rádió: elérhetetlen állomásnál megáll, és nem lép a lejátszási listára"""
        w, m = self.radio_with_fake_urls()
        w.queue, w.queue_index = [track("stereo.flac"), track("masik.mp3")], 0
        w.radio_panel.stations[0].url = "http://halott"
        with mock.patch.object(engine, "LIVE_DELAYS", (0.01,) * 8):
            w._radio_activated(w.radio_panel.stations[0])
            self.assertTrue(wait_until(lambda: not w.radio_on))
            spin(60)
        self.assertEqual({path for path, _start in m.loads}, {"http://halott"})
        self.assertEqual(w.live_label.text(), "LEÁLLÍTVA")

    def test_own_stream_edit_and_delete_while_playing(self) -> None:
        """Rádió: a szóló saját stream szerkesztése és törlése"""
        w, m = self.radio_with_fake_urls()
        st = Station("Saját", "pop", "Pop", "", "MP3", 192, "http://adas", own=True)
        w.radio_store.save_own(st)
        self.addCleanup(lambda: w.radio_store.delete_own(st))
        w.radio_panel.stations.append(st)
        w._radio_activated(st)
        self.assertTrue(wait_until(lambda: m.current_ao))
        values = {"name": "Új név", "url": "http://masik", "genre": "jazz", "group": "Jazz",
                  "country": "HU", "talk": False, "codec": "MP3", "bitrate": 128}
        with mock.patch.object(main_window, "StreamDialog") as dialog:
            dialog.return_value.exec.return_value = dialog.Accepted
            dialog.return_value.values.return_value = values
            w._edit_stream(st)
        self.assertTrue(wait_until(lambda: m.path == "http://masik" and m.current_ao))
        self.assertEqual((w.np_title.text(), w.radio_store.stations()[-1].name), ("Új név", "Új név"))
        w._remove_stream(st)
        self.assertTrue(m.idle_active)
        self.assertIsNone(w.radio_playing)
        self.assertNotIn(st, w.radio_panel.stations)
        self.assertEqual(w.radio_side.history.count(), len(w.radio_store.history(w.radio_panel.stations)))

    def test_volume_wheel_is_fine_for_the_soundbar(self) -> None:
        """Hangerő: a görgő soundbar módban 1%-ot lép"""
        slider = main_window.VolumeSlider(Qt.Horizontal)
        slider.setRange(0, 50)
        slider.setValue(8)
        slider.fine = True

        def wheel(delta: int) -> None:
            pos = QPointF(5, 5)
            APP.sendEvent(slider, QWheelEvent(pos, pos, QPoint(), QPoint(0, delta), Qt.NoButton,
                                              Qt.NoModifier, Qt.NoScrollPhase, False))
        wheel(120)
        self.assertEqual(slider.value(), 9)
        wheel(-240)
        self.assertEqual(slider.value(), 7)
        wheel(60)
        wheel(60)
        self.assertEqual(slider.value(), 8)

    def test_side_tabs_switch_source_and_view(self) -> None:
        """Bal szélső fülek: Helyi / NAS / Rádió, a helyi nézet megmarad"""
        w, _m = self.open_window()
        tabs = w.side_tabs
        self.assertEqual((w.source, w.view), ("local", "artist"))
        self.assertTrue(tabs.tabs["local"].isChecked())
        self.assertTrue(w.local_switch.isVisible())
        w.view_buttons["folder"].click()
        self.assertEqual(w.view, "folder")
        self.assertIs(w.side_stack.currentWidget(), w.folder_tree)

        tabs.tabs["nas"].click()
        self.assertEqual((w.source, w.view), ("nas", "nas"))
        self.assertIs(w.side_stack.currentWidget(), w.nas_side)
        self.assertEqual(w.center_pages.currentIndex(), 2)
        self.assertFalse(w.local_switch.isVisible())

        tabs.tabs["radio"].click()
        self.assertEqual((w.source, w.view), ("radio", "radio"))
        self.assertEqual(w.center_pages.currentIndex(), 1)
        self.assertFalse(w.local_switch.isVisible())

        tabs.tabs["local"].click()  # az utoljára használt helyi nézet nyílik meg
        self.assertEqual(w.view, "folder")
        self.assertTrue(w.view_buttons["folder"].isChecked())
        self.assertEqual(w.center_pages.currentIndex(), 0)
        w.source_actions["nas"].trigger()
        self.assertEqual(w.view, "nas")
        self.assertTrue(tabs.tabs["nas"].isChecked())
        self.assertFalse(tabs.tabs["local"].isChecked())
        w.view_actions["album"].trigger()  # a menüből a helyi nézetbe vált
        self.assertEqual((w.source, w.view), ("local", "album"))
        self.assertEqual(self.settings.value("view/local"), "album")
