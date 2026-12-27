"""Effektek: Fade In / Fade Out a lejátszó szűrőláncában és a Beállításokban."""

import os

from player import test_tone
from tests.base import AudioTestCase, spin, wait_until
from tests.fake_mpv import HDMI
from tests.test_main_window import WindowTestCase
from ui.effects_settings import EffectsSettingsPanel, fade_label, fade_times


class EngineFadeTest(AudioTestCase):
    def test_fade_in_is_in_chain_before_loading(self) -> None:
        """Fade In: már a betöltéskor a láncban van (különben az első pillanat teljes hangerővel szólna)"""
        p, m = self.make_player()
        p.set_fade(3, 0)
        p.play("stereo.flac")
        self.assertIn("afade@fin=t=in:st=0:d=3.000", m.af)
        self.assertNotIn("fout", m.af)

    def test_fade_out_from_duration(self) -> None:
        """Fade Out: az elhalkulás a szám hosszából számolva a végén kezdődik"""
        p, m = self.make_player()
        p.set_fade(2, 5)
        self.start(p, "stereo.flac")  # a fake mpv-ben 200 mp hosszú
        self.assertIn("afade@fin=t=in:st=0:d=2.000", m.af)
        self.assertIn("afade@fout=t=out:st=195.000:d=5.000", m.af)

    def test_fade_after_normalization_before_ac3(self) -> None:
        """A fade a loudnorm és az EQ után, az AC3-kódoló előtt jön"""
        p, m = self.make_player()
        p.set_normalization("auto", -18)
        p.set_equalizer([1.0] * 10, 0.0)
        p.set_audio_output("alsa", HDMI, "", ac3=True)
        p.set_fade(1, 1)
        self.start(p, "film.ac3")
        order = [m.af.index(k) for k in ("loudnorm", "equalizer@b0", "afade@fin", "lavcac3enc")]
        self.assertEqual(order, sorted(order))

    def test_short_track_scales_down(self) -> None:
        """Rövid szám: a felerősítés és az elhalkulás arányosan rövidül"""
        p, m = self.make_player()
        p.set_fade(8, 8)
        p._fade_dur = 10.0
        spec = p._fade_spec()
        self.assertIn("afade@fin=t=in:st=0:d=5.000", spec)
        self.assertIn("afade@fout=t=out:st=5.000:d=5.000", spec)

    def test_no_fade_on_radio(self) -> None:
        """Rádióadásnál nincs fade, utána a fájlnál újra van"""
        p, m = self.make_player()
        p.set_fade(2, 2)
        self.start(p, "stereo.flac")
        self.assertIn("afade", m.af)
        p.play_stream("http://adas")
        self.assertTrue(wait_until(lambda: "afade" not in (m.af or "")))
        spin(50)
        p.play("masik.mp3")
        self.assertIn("afade@fin", m.af)

    def test_change_applies_to_current_track(self) -> None:
        """A most szóló számra is azonnal hat, és kikapcsolva eltűnik a láncból"""
        p, m = self.make_player()
        self.start(p, "stereo.flac")
        self.assertNotIn("afade", m.af or "")
        p.set_fade(0, 4)
        self.assertIn("afade@fout=t=out:st=196.000:d=4.000", m.af)
        p.set_fade(0, 0)
        self.assertNotIn("afade", m.af or "")

    def test_next_track_gets_its_own_fade_out(self) -> None:
        """Következő szám: az előző szám elhalkulási pontja nem marad a láncban"""
        p, m = self.make_player()
        p.set_fade(0, 3)
        self.start(p, "stereo.flac")
        p.play("masik.mp3")
        self.assertNotIn("fout", m.af or "", "betöltés előtt még nem tudható a hossz")
        self.assertTrue(wait_until(lambda: "afade@fout" in (m.af or "")))


class PreviewTest(AudioTestCase):
    def test_preview_then_back_to_same_place(self) -> None:
        """Kipróbálás: a próbahang a saját fade-jével szól, utána a szám ugyanonnan folytatódik"""
        p, m = self.make_player()
        p.set_fade(0, 0)
        self.start(p, "stereo.flac")
        m.time_pos = 42.0
        done = []
        p.preview_finished.connect(lambda: done.append(True))
        positions = []
        p.position_changed.connect(positions.append)
        m.files["proba.wav"] = ("pcm_s16le", 2)
        p.start_preview("proba.wav", 2, 3)
        self.assertTrue(p.previewing)
        self.assertIn("afade@fin=t=in:st=0:d=2.000", m.af)
        self.assertTrue(wait_until(lambda: "afade@fout" in (m.af or "")))
        m.time_pos = 5.0  # a próbahang ideje: nem kerülhet a csúszkára
        p._on_pos("time-pos", 5.0)
        during = list(positions)
        m._finish(b"eof")  # a próbahang végigért
        self.assertTrue(wait_until(lambda: done))
        self.assertFalse(p.previewing)
        self.assertEqual(m.loads[-1], ("stereo.flac", 42.0))
        self.assertEqual(p._fade, (0.0, 0.0), "a beállított fade áll vissza")
        self.assertTrue(wait_until(lambda: "afade" not in (m.af or "")))
        self.assertNotIn("track_ended", self.names())
        self.assertEqual(during, [], "a próbahang ideje nem került a csúszkára")

    def test_paused_stays_paused(self) -> None:
        """Szünetelt szám a próba után is szünetben marad"""
        p, m = self.make_player()
        self.start(p, "stereo.flac")
        p.toggle_pause()
        m.files["proba.wav"] = ("pcm_s16le", 2)
        p.start_preview("proba.wav", 1, 1)
        self.assertFalse(m.pause, "a próbahang szóljon")
        p.stop_preview()
        self.assertTrue(m.pause)
        self.assertEqual(m.loads[-1][0], "stereo.flac")

    def test_radio_restarts_after_preview(self) -> None:
        """Rádió közben: a próba után az adás indul újra"""
        p, m = self.make_player()
        p.play_stream("http://adas")
        self.assertTrue(wait_until(lambda: m.current_ao))
        m.files["proba.wav"] = ("pcm_s16le", 2)
        p.start_preview("proba.wav", 1, 1)
        self.assertIn("afade@fin", m.af, "a próbahangon van fade, akkor is, ha előtte rádió szólt")
        p.stop_preview()
        self.assertEqual(m.loads[-1][0], "http://adas")
        self.assertTrue(p._live)

    def test_other_playback_drops_preview(self) -> None:
        """Ha közben más szám indul, nincs visszaállítás"""
        p, m = self.make_player()
        self.start(p, "stereo.flac")
        m.files["proba.wav"] = ("pcm_s16le", 2)
        p.start_preview("proba.wav", 1, 1)
        p.play("masik.mp3")
        self.assertFalse(p.previewing)
        spin(100)
        self.assertEqual(m.loads[-1][0], "masik.mp3")

    def test_tone_file(self) -> None:
        """Próbadallam: a hossz a fade-ekből, egyenletes szint, gyorsítótárból másodszor"""
        self.assertEqual(test_tone.length_for(0.5, 0.5), test_tone.MIN_LENGTH)
        self.assertEqual(test_tone.length_for(3, 5), 12.0)
        samples = test_tone.build(6.0)
        self.assertEqual(samples.shape, (6 * test_tone.RATE, 2))
        self.assertLessEqual(abs(samples).max(), test_tone.LEVEL + 1e-6)
        # egyenletes: másodpercenként közel azonos az átlagos szint
        rate = test_tone.RATE
        levels = [abs(samples[i * rate:(i + 1) * rate, 0]).mean() for i in range(1, 5)]
        self.assertLess(max(levels) / min(levels), 1.4)
        path = test_tone.fade_test_file(3, 5)
        self.assertTrue(path.endswith("fade-proba-12s.wav"))
        mtime = os.path.getmtime(path)
        self.assertEqual(test_tone.fade_test_file(3, 5), path)
        self.assertEqual(os.path.getmtime(path), mtime)


class EffectsSettingsTest(WindowTestCase):
    def test_labels_and_limits(self) -> None:
        """Érték-felirat és a tartomány"""
        self.assertEqual((fade_label(0), fade_label(2.5), fade_label(10)), ("Ki", "2,5 mp", "10 mp"))
        self.assertEqual(fade_times(self.settings), (0.0, 0.0), "alapból kikapcsolva")
        self.settings.setValue("effects/fade_in", 99)
        self.settings.setValue("effects/fade_out", "rossz")
        self.assertEqual(fade_times(self.settings), (0.0, 0.0), "kikapcsolva az érték nem hat")
        self.settings.setValue("effects/fade_in_on", True)
        self.settings.setValue("effects/fade_out_on", True)
        self.assertEqual(fade_times(self.settings), (10.0, 3.0))

    def test_panel_saves_and_window_applies(self) -> None:
        """Beállítások → Audió → Effektek: mentés, és a lejátszó megkapja"""
        from ui.settings_dialog import SettingsDialog
        w, _m = self.open_window()
        dialog = SettingsDialog(self.settings, False, w, player=w.player)
        self.addCleanup(dialog.deleteLater)
        tabs = [dialog.audio_tabs.tabText(i) for i in range(dialog.audio_tabs.count())]
        self.assertEqual(tabs, ["Általános", "Effektek", "MIDI"])
        panel: EffectsSettingsPanel = dialog.effects_panel
        self.assertFalse(panel.fade_in.slider.isEnabled(), "kikapcsolva nem állítható")
        self.assertEqual(panel.fade_in.value_lbl.text(), "Ki (3 mp)")
        self.assertFalse(panel.try_btn.isEnabled())
        panel.fade_in.check.setChecked(True)
        panel.fade_in.slider.setValue(5)
        panel.fade_out.slider.setValue(16)  # kikapcsolva marad: az érték megmarad, de nem hat
        self.assertEqual(panel.fade_in.value_lbl.text(), "2,5 mp")
        self.assertTrue(panel.try_btn.isEnabled())
        dialog.accept()
        self.assertEqual(fade_times(self.settings), (2.5, 0.0))
        self.assertEqual(self.settings.value("effects/fade_out", type=float), 8.0)
        w._apply_volume_settings()
        self.assertEqual(w.player._fade, (2.5, 0.0))

    def test_try_button_plays_and_closing_restores(self) -> None:
        """Kipróbálás gomb: szól a próbadallam; az ablak bezárásakor a korábbi zene jön vissza"""
        from ui.settings_dialog import SettingsDialog
        w, m = self.open_window()
        w.play_tracks([{"path": "stereo.flac", "title": "x", "artist": "y", "album": "z",
                        "duration": 200}], 0)
        self.assertTrue(wait_until(lambda: m.current_ao))
        dialog = SettingsDialog(self.settings, False, w, player=w.player)
        self.addCleanup(dialog.deleteLater)
        panel = dialog.effects_panel
        panel.fade_out.check.setChecked(True)
        m.files[test_tone.fade_test_file(0, panel.fade_out.seconds())] = ("pcm_s16le", 2)
        panel.try_btn.click()
        self.assertTrue(w.player.previewing)
        self.assertEqual(panel.try_btn.text(), "Leállítás")
        self.assertIn("fade-proba", m.loads[-1][0])
        dialog.reject()
        self.assertFalse(w.player.previewing)
        self.assertEqual(m.loads[-1][0], "stereo.flac")
