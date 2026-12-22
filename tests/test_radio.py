"""Élő adás a lejátszómotorban: újracsatlakozás, „most szól” szöveg."""

import unittest
from unittest import mock

from library.radio import clean_title
from player import engine
from tests.base import AudioTestCase, spin, wait_until
from tests.fake_mpv import HDMI

URL = "http://adas"


class LiveStreamTest(AudioTestCase):
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(engine, "LIVE_DELAYS", (0.01,) * 4)
        patcher.start()
        self.addCleanup(patcher.stop)

    def live(self):
        player, m = self.make_player()
        for name in ("stream_state", "stream_failed", "track_ended"):
            getattr(player, name).connect(lambda *args, n=name: self.log.append((n, *args)))
        player.play_stream(URL)
        self.assertTrue(wait_until(lambda: m.current_ao))
        return player, m

    def test_reconnects_after_drop(self) -> None:
        """Megszakadt adás: újracsatlakozik, és nem számít a szám végének"""
        _player, m = self.live()
        m.end_of_file()
        self.assertTrue(wait_until(lambda: len(m.loads) == 2 and m.current_ao))
        self.assertEqual([e[1] for e in self.log if e[0] == "stream_state"],
                         ["connecting", "playing", "reconnecting", "playing"])
        self.assertNotIn("track_ended", self.names())

    def test_gives_up_when_the_network_stays_down(self) -> None:
        """Tartósan megszakadt adás: a próbák után feladja"""
        player, m = self.live()
        with mock.patch.dict(m.files):
            del m.files[URL]
            m.end_of_file()
            self.assertTrue(wait_until(lambda: "stream_failed" in self.names()))
        self.assertEqual(len(m.loads), 1 + 4)
        self.assertFalse(player.is_live)

    def test_stop_cancels_reconnect(self) -> None:
        """Leállítás újracsatlakozás közben: nem indul újra"""
        player, m = self.live()
        with mock.patch.object(engine, "LIVE_DELAYS", (0.05,) * 4):
            m.end_of_file()
            self.assertTrue(wait_until(lambda: ("stream_state", "reconnecting") in self.log))
            player.stop()
            spin(120)
        self.assertEqual(len(m.loads), 1)

    def test_output_switch_restarts_from_live(self) -> None:
        """Kimenetváltás adás közben: az élő ponttól folytatja"""
        player, m = self.live()
        player.set_audio_output()  # a főablak induláskor mindig beállítja; csak az ettől eltérő a váltás
        m.time_pos = 42.0
        player.set_audio_output("alsa", HDMI)
        self.assertTrue(wait_until(lambda: len(m.loads) == 2 and m.current_ao))
        self.assertEqual(m.loads[-1], (URL, 0.0))
        self.assertTrue(player.is_live)


class CleanTitleTest(unittest.TestCase):
    def test_titles(self) -> None:
        """A „most szól” szöveg tisztítása"""
        for raw, wanted in (
            ("EDDA - Elhagyom A Varost", "EDDA – Elhagyom A Varost"),
            ("Bach, C. P. E. - Esz-dúr oboaverseny - 3.tétel", "Bach, C. P. E. – Esz-dúr oboaverseny - 3.tétel"),
            ("Pet\u0151 - Sz\u0171k".encode("iso8859_2"), "Pet\u0151 – Sz\u0171k"),
            ("Kossuth Radio", ""), ("Zeneben elso!", ""), ("AzuraCast.com - AzuraCast is Live!", ""),
            ("Radio Swiss Jazz - www.radioswissjazz.ch", ""), ("", ""), (" - ", ""), (None, ""),
        ):
            self.assertEqual(clean_title(raw), wanted)
