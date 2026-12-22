"""Élő adás a lejátszómotorban: újracsatlakozás, „most szól” szöveg."""

import unittest
from datetime import datetime
from unittest import mock

from library import now_playing, webinfo
from library.radio import builtin_stations, clean_title, is_slogan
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
            ("Be your own sugar daddy - tilos.hu", ""),
        ):
            self.assertEqual(clean_title(raw), wanted)

    def test_slogans_are_not_songs(self) -> None:
        """Az állomás neve előadóként: szlogen, nem szám"""
        self.assertTrue(is_slogan("90.9 Jazzy rádió – Egyutt vagyunk", "Jazzy Rádió"))
        self.assertTrue(is_slogan("Klasszik Radio 92.1 – Klasszikusok konnyeden", "Klasszik Rádió 92.1"))
        self.assertFalse(is_slogan("Piramis – Ajandek", "Rock FM 103.9"))
        self.assertFalse(is_slogan("Queen – Radio Ga Ga", "Rádió 1"))


def retro(**song) -> dict:
    first = {"status": "playing", "artist": "Beatrice", "title": "8 Óra Munka", "length": "180000",
             "idopont": "2026-12-22 16:00:00"} | song
    clock = dict(year="2026", month="12", date="22", hours="16", minutes="02", seconds="30")
    return {"time_current": clock, "player": [first, {"idopont": "2026-12-22 16:03:00"}]}


class NowPlayingTest(unittest.TestCase):
    NOW = datetime(2026, 12, 22, 16, 2, 35)

    def test_retro(self) -> None:
        """Számcím a honlapról: szám, reklám, szlogen és elavult válasz"""
        parse = now_playing.parse_retro
        self.assertEqual(parse(retro(), self.NOW), ("Beatrice – 8 Óra Munka", 32))
        self.assertEqual(parse(retro(length="60000"), self.NOW)[0], "")   # rég véget ért: reklám
        self.assertEqual(parse(retro(artist=""), self.NOW)[0], "")        # az állomás szlogenje
        self.assertEqual(parse(retro(status="future"), self.NOW)[0], "")
        self.assertEqual(parse(retro(), datetime(2026, 12, 22, 17, 30))[0], "")

    def test_watcher(self) -> None:
        """Számcím a honlapról: jelzés változáskor, hibánál üres, leállítás után semmi"""
        st = next(s for s in builtin_stations() if s.name == "Radio Paradise")
        answers = [{"artist": "A", "title": "B", "time": 5}]
        def get(_url, retries=0):
            if not answers:
                raise webinfo.Offline("nincs hálózat")
            return answers[0]
        got: list[str] = []
        n = now_playing.NowPlaying()
        n.title.connect(got.append)
        with mock.patch.object(webinfo, "_get_json", get):
            n.start(st)
            self.assertTrue(wait_until(lambda: got == ["A – B"]))
            self.assertEqual(n._timer.interval(), now_playing.MIN_WAIT * 1000)
            answers.clear()
            n._fetch()
            self.assertTrue(wait_until(lambda: got == ["A – B", ""]))
            answers.append({"artist": "C", "title": "D"})
            n._fetch()
            n.stop()
            spin(50)
        self.assertEqual(got, ["A – B", ""])
        self.assertFalse(n._timer.isActive())
