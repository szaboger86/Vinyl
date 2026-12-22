"""A rádió mentett adatai, a saját streamek ablaka és a cím kipróbálása."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from library.radio import Station
from library.radio_store import RadioStore
from player.stream_probe import StreamProbe, _bitrate
from tests.base import AudioTestCase, wait_until
from ui.stream_dialog import StreamDialog, valid_url


def own(name: str = "Saját", url: str = "http://adas") -> Station:
    return Station(name, "pop", "Pop", "HU", "MP3", 192, url, own=True)


class RadioStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "radio.db"

    def open(self) -> RadioStore:
        store = RadioStore(self.path)
        self.addCleanup(store.close)
        return store

    def test_everything_survives_a_restart(self) -> None:
        """Rádió: kedvencek, előzmények és saját streamek újraindítás után"""
        store = self.open()
        stations = store.stations()
        mine = own()
        self.assertTrue(store.save_own(mine))
        stations.append(mine)
        for st in (stations[2], mine):
            st.favorite = True
            store.save_favorite(st)
        for st in (stations[0], mine, stations[1], stations[0]):
            store.add_history(st)
        mine.name = "Átnevezve"
        store.save_own(mine)

        store = self.open()
        again = store.stations()
        self.assertEqual([st.name for st in again if st.favorite], ["Bartók Rádió", "Átnevezve"])
        self.assertEqual([st.name for st in store.history(again)], ["Kossuth Rádió", "Petőfi Rádió", "Átnevezve"])

    def test_heard_songs(self) -> None:
        """Rádió: a hallott számok megmaradnak, az ismétlődő nem kerül be kétszer"""
        store = self.open()
        self.assertIsNotNone(store.add_song("Retro Rádió", "EDDA – Éjjel érkezem"))
        self.assertIsNone(store.add_song("Retro Rádió", "EDDA – Éjjel érkezem"))
        store.add_song("Rock FM", "Piramis – Ajándék")
        with mock.patch("library.radio_store.SONG_LIMIT", 2):
            store.add_song("Retro Rádió", "LGT – Egy elfelejtett szó")
        store = self.open()
        self.assertEqual([s[2] for s in store.songs()], ["LGT – Egy elfelejtett szó", "Piramis – Ajándék"])
        store.clear_songs()
        self.assertEqual(store.songs(), [])

    def test_deleted_stream_leaves_nothing_behind(self) -> None:
        """Rádió: a törölt saját stream helyére felvett új nem örökli a kedvenc-jelölést"""
        store = self.open()
        mine = own()
        store.save_own(mine)
        mine.favorite = True
        store.save_favorite(mine)
        store.add_history(mine)
        store.delete_own(mine)
        store.save_own(own("Másik"))
        stations = store.stations()
        self.assertFalse(stations[-1].favorite)
        self.assertEqual(store.history(stations), [])

    def test_broken_file_is_kept(self) -> None:
        """Rádió: sérült adatfájlnál is elindul, és a fájlhoz nem nyúl"""
        self.path.write_bytes(b"ez nem adatbazis" * 100)
        with self.assertLogs("vinyl", "ERROR"):
            store = self.open()
        self.assertTrue(store.stations())
        self.assertTrue(self.path.read_bytes().startswith(b"ez nem adatbazis"))


class StreamDialogTest(AudioTestCase):
    def dialog(self, *args) -> StreamDialog:
        d = StreamDialog(*args)
        self.addCleanup(d.deleteLater)
        return d

    def test_probe_fills_in_the_quality(self) -> None:
        """Saját stream: mentés előtt kipróbálja a címet, és kiolvassa a minőséget"""
        d = self.dialog([])
        d.url_edit.setText(" http://adas ")
        d._save()
        self.assertTrue(wait_until(lambda: d.result() == StreamDialog.Accepted))
        v = d.values()
        self.assertEqual((v["url"], v["codec"], v["bitrate"], v["name"]), ("http://adas", "MP3", 192, "adas"))
        self.assertFalse(d.probe.running)

    def test_dead_address_can_still_be_saved(self) -> None:
        """Saját stream: a nem induló cím csak külön kérésre menthető"""
        d = self.dialog([])
        d.url_edit.setText("http://halott")
        d._save()
        self.assertTrue(wait_until(lambda: d.save_btn.text() == "Mentés így is"))
        self.assertEqual(d.result(), 0)
        d._save()
        self.assertEqual(d.result(), StreamDialog.Accepted)

    def test_bad_and_duplicate_addresses(self) -> None:
        """Saját stream: hibás vagy már felvett cím nem menthető"""
        d = self.dialog([own("Régi")])
        for url in ("", "file:///etc/passwd", "http://", "http://adas"):
            d.url_edit.setText(url)
            d._save()
            self.assertEqual((d.result(), d.probe.running), (0, False), url)
        self.assertIn("Régi", d.status.text())
        self.assertTrue(valid_url("https://pelda.hu:8443/adas"))

    def test_silent_server_times_out(self) -> None:
        """Saját stream: néma kiszolgálónál a próba véget ér"""
        with mock.patch("player.stream_probe.TIMEOUT", 400):
            probe, errors = StreamProbe(), []
            probe.failed.connect(errors.append)
            probe.start("http://adas")
            probe._mpv.__dict__["_load_id"] += 1  # a betöltés sosem fejeződik be
            self.assertTrue(wait_until(lambda: errors))
        self.assertFalse(probe.running)

    def test_bitrate(self) -> None:
        """Bitráta: a közölt érték számít, FLAC-nál a mért"""
        self.assertEqual(_bitrate("MP3", "128", 191_000), 128)
        self.assertEqual(_bitrate("AAC", None, 97_100), 96)
        self.assertEqual(_bitrate("FLAC", "1441", 917_487), 917)
        self.assertEqual(_bitrate("MP3", b"", None), 0)
