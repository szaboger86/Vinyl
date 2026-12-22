"""Az asztal médiavezérlője (MPRIS): mit mutat, és mit csinálnak a gombjai. A D-Bus utánzott."""

import unittest
from unittest import mock

from PySide6.QtDBus import QDBusObjectPath

from tests.base import spin, wait_until
from tests.test_main_window import MainWindowTest as _Base, track
from ui import main_window, mpris


class FakeBus:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.names: list[str] = []

    def registerObject(self, *_args) -> bool:  # noqa: N802
        return True

    def registerService(self, name) -> bool:  # noqa: N802
        self.names.append(name)
        return len(self.names) > 1  # az elsőt már egy másik példány foglalja

    def unregisterService(self, name) -> None:  # noqa: N802
        self.names.remove(name)

    def unregisterObject(self, _path) -> None: ...  # noqa: N802

    def send(self, msg) -> None:
        self.sent.append(msg.arguments()[1])


class MprisTest(_Base):
    def open_mpris(self):
        self.bus = FakeBus()
        for patcher in (mock.patch.object(main_window, "Mpris", mpris.Mpris),
                        mock.patch.object(mpris.QDBusConnection, "sessionBus", lambda: self.bus)):
            patcher.start()
            self.addCleanup(patcher.stop)
        w, m = self.open_window()
        w.radio_panel.stations[0].url = "http://adas"
        return w, m, w.mpris._player

    def get(self, w, key):
        return w._mpris_state()[key]

    def test_music(self) -> None:
        """Médiavezérlő: zene adatai, szünet, léptetés, tekerés"""
        w, m, p = self.open_mpris()
        self.assertEqual(self.get(w, "Metadata"), {})
        w.play_tracks([track("stereo.flac"), track("masik.mp3")], 0)
        self.assertTrue(wait_until(lambda: m.current_ao))
        data = self.get(w, "Metadata")
        self.assertEqual((data["xesam:title"], data["xesam:artist"], data["xesam:album"], data["mpris:length"]),
                         ("stereo.flac", ["Előadó"], "Album", 200_000_000))
        self.assertTrue(data["mpris:artUrl"].startswith("file:///"))
        p.Play()  # már szól: nem szabad szüneteltetnie
        spin(20)
        self.assertEqual(self.get(w, "PlaybackStatus"), "Playing")
        p.Pause()
        self.assertTrue(wait_until(lambda: self.get(w, "PlaybackStatus") == "Paused"))
        p.SetPosition(data["mpris:trackid"], 30_000_000)
        self.assertTrue(wait_until(lambda: m.time_pos == 30))
        p.SetPosition(QDBusObjectPath("/mas/szam"), 60_000_000)  # közben számot váltott: nem érvényes
        p.Seek(-10_000_000)
        self.assertTrue(wait_until(lambda: m.time_pos == 20))
        p.Next()
        self.assertTrue(wait_until(lambda: w.queue_index == 1 and m.current_ao))
        self.assertFalse(self.get(w, "CanGoNext"))  # a lista vége
        p.setProperty("LoopStatus", "Playlist")
        self.assertTrue(w.repeat and self.get(w, "CanGoNext"))
        p.setProperty("LoopStatus", "Track")  # a KDE gombjának harmadik állása: nálunk kikapcsol
        self.assertFalse(w.repeat)
        w._playlist_insert([track("stereo.flac")])
        self.assertTrue(self.get(w, "CanGoNext"))
        p.Stop()
        self.assertTrue(wait_until(lambda: self.get(w, "PlaybackStatus") == "Stopped"))

    def test_radio(self) -> None:
        """Médiavezérlő: rádió állomásneve és számcíme, leállítás és folytatás"""
        w, m, p = self.open_mpris()
        st = w.radio_panel.stations[0]
        w._radio_activated(st)
        self.assertTrue(wait_until(lambda: m.current_ao))
        self.assertEqual(self.get(w, "Metadata")["xesam:title"], "Kossuth Rádió")
        m.metadata = {"icy-title": "EDDA - Elhagyom a várost"}
        data = self.get(w, "Metadata")
        self.assertEqual((data["xesam:title"], data["xesam:artist"], data["xesam:album"]),
                         ("Elhagyom a várost", ["EDDA"], "Kossuth Rádió"))
        self.assertFalse(self.get(w, "CanSeek"))
        p.PlayPause()
        self.assertTrue(wait_until(lambda: m.idle_active))
        self.assertEqual(self.get(w, "PlaybackStatus"), "Paused")
        p.Play()
        self.assertTrue(wait_until(lambda: m.current_ao))

    def test_only_changes_are_sent(self) -> None:
        """Médiavezérlő: csak a tényleges változás megy ki; hangerő, keverés, ismétlés"""
        w, _m, _p = self.open_mpris()
        spin(100)
        self.bus.sent.clear()
        w._mpris_update()
        spin(100)
        self.assertEqual(self.bus.sent, [])
        w.mpris.actions["volume"](0.3)
        w.mpris.actions["shuffle"](True)
        w.mpris.actions["repeat"](True)
        spin(100)
        self.assertEqual(self.bus.sent, [{"Volume": 0.3, "Shuffle": True, "LoopStatus": "Playlist"}])
        self.assertEqual((w.vol_slider.value(), w.shuffle, w.repeat), (30, True, True))
        self.assertIn(".instance", self.bus.names[-1])


for _name in [n for n in dir(_Base) if n.startswith("test_")]:  # az örököltek ne fussanak újra
    setattr(MprisTest, _name, None)
del _Base


if __name__ == "__main__":
    unittest.main()
