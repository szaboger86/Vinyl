"""A csúszka és a soundbar szintje „közvetlenül a soundbarra” módban (hálózat nélkül)."""

from app_paths import app_settings
from player.soundbar import SoundbarVolume
from tests.base import AudioTestCase, spin, wait_until
from tests.fake_mpv import HDMI


class SoundbarVolumeTest(AudioTestCase):
    def open_bar(self, real: int, known: int = -1, spdif: str = "", ac3: bool = True):
        settings = app_settings()
        settings.clear()
        if known >= 0:
            settings.setValue("audio/soundbar_level", known)
        player, m = self.make_player()
        player.set_volume(50)
        player.set_audio_output("alsa", HDMI, spdif, ac3=ac3)
        bar = SoundbarVolume(player, settings)
        bar.configure("", True)
        bar._on_status(real, False)
        return bar, player, m

    def play(self, bar, player, m, path: str) -> None:
        bar.prepare(lambda: player.play(path))
        self.assertTrue(wait_until(lambda: m.current_ao))
        spin(10)

    def test_slider_and_mute_change_the_sent_sound(self) -> None:
        """Soundbar: a csúszka és a némítás a kiküldött hangot halkítja (rádiónál is)"""
        for ac3 in (True, False):  # AC3 módban szűrő halkít, anélkül az mpv saját hangereje
            bar, player, m = self.open_bar(10, known=10, ac3=ac3)

            def gain() -> float:
                return m.vol_gain * (m.volume / 100) ** 3 if ac3 else (m.volume / 100) ** 3
            self.play(bar, player, m, "http://adas")
            self.assertAlmostEqual(gain(), 1.0, places=4)
            bar.set_level(5)
            self.assertAlmostEqual(gain(), 0.125, places=4)
            bar.set_muted(True)
            self.assertAlmostEqual(gain(), 0.0, places=4)
            bar.set_muted(False)
            self.assertAlmostEqual(gain(), 0.125, places=4)
            bar.set_level(40)
            self.assertEqual(bar.level, 10, "a soundbar szintje a felső határ")

    def test_starts_from_the_last_level(self) -> None:
        """Soundbar: hangosabbra állított soundbarnál a legutóbbi szintről indul"""
        bar, player, m = self.open_bar(24, known=8)
        self.play(bar, player, m, "stereo.flac")
        self.assertEqual(bar.level, 8)
        self.assertAlmostEqual(m.opened[-1][2], 100)
        self.assertAlmostEqual(m.vol_gain, (8 / 24) ** 3, places=4)

    def test_remote_is_followed(self) -> None:
        """Soundbar: a csúszka követi a távirányítót"""
        bar, player, m = self.open_bar(8, known=8)
        seen = []
        bar.remote_changed.connect(lambda *args: seen.append(args))
        self.play(bar, player, m, "stereo.flac")
        bar._on_status(12, False)
        self.assertEqual((bar.level, seen), (12, [(12, False)]))

    def test_raw_only_reports_and_pauses_when_trimmed(self) -> None:
        """Soundbar: nyers bitstreamnél a csúszka csak visszajelez, és hangugrás előtt szünet van"""
        bar, player, m = self.open_bar(12, known=12, spdif="ac3")
        self.play(bar, player, m, "stereo.flac")
        bar.set_level(6)
        player.play("film.ac3")
        self.assertTrue(wait_until(lambda: player.output_kind == "raw"))
        spin(10)
        self.assertTrue(m.pause)
        self.assertFalse(bar.controllable)
        self.assertEqual(bar.level, 12)
        self.assertEqual(app_settings().value("audio/soundbar_level", type=int), 6)
