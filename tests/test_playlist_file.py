"""Lejátszólista-fájlok: mentés, betöltés, és a főablak listájának cseréje."""

import os
import tempfile
from pathlib import Path
from unittest import mock

from library import playlist_file
from tests.base import wait_until
from tests.fake_mpv import FakeMPV
from tests.test_main_window import MainWindowTest as _Window
from tests.test_main_window import track
from ui import main_window


class PlaylistFileTest(_Window):
    def setUp(self) -> None:
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        patcher = mock.patch("library.scanner.probe_duration", lambda _p: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def file(self, name: str) -> str:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return str(path)

    def load(self, name: str, data: bytes):
        (self.dir / name).write_bytes(data)
        return playlist_file.load(str(self.dir / name), lambda _p: None)

    def test_round_trip(self) -> None:
        """Lejátszólista: M3U és PLS mentés után ugyanazok a számok jönnek vissza"""
        paths = [self.file("lista/#1 Őrült.mp3"), self.file("lista/al/b.flac"), self.file("máshol/ c .mp3")]
        tracks = [{**track(p), "title": f"Cím - {n}"} for n, p in enumerate(paths)]
        for suffix in playlist_file.SUFFIXES:
            target = str(self.dir / "lista" / f"x{suffix}")
            playlist_file.save(target, tracks)
            text = Path(target).read_text("utf-8")
            self.assertIn("./#1 Őrült.mp3", text)
            self.assertNotIn(os.path.dirname(paths[1]), text)
            self.assertIn(paths[2], text)
            loaded = playlist_file.load(target, lambda _p: None)
            self.assertEqual([t["path"] for t in loaded.tracks], paths)
            self.assertEqual([t["title"] for t in loaded.tracks], ["Cím - 0", "Cím - 1", "Cím - 2"])
            self.assertEqual((loaded.tracks[0]["artist"], loaded.tracks[0]["duration"]), ("Előadó", 200))
            self.assertEqual((loaded.missing, loaded.streams), ([], 0))

    def test_foreign_lists(self) -> None:
        """Lejátszólista: régi Winamp-lista, file:// cím, hiányzó fájl és internetes cím"""
        song, spaced = self.file("Zene/Őszi szél.mp3"), self.file("a b.mp3")
        got = self.load("w.m3u", "#EXTM3U\r\n#EXTINF:12,Őszi\r\nZene\\Őszi szél.mp3\r\nC:\\nincs.mp3\r\n".encode("cp1250"))
        self.assertEqual([t["path"] for t in got.tracks], [song])
        self.assertEqual((got.tracks[0]["title"], got.missing), ("Őszi", ["C:\\nincs.mp3"]))
        uri = Path(spaced).as_uri().encode()
        got = self.load("p.pls", b"\xef\xbb\xbf[Playlist]\nfile2=http://adas/\nFILE1=" + uri + b"\nNumberOfEntries=2\n")
        self.assertEqual(([t["path"] for t in got.tracks], got.streams), ([spaced], 1))

    def open_list(self, w, paths: list[str]) -> None:
        target = str(self.dir / "be.m3u")
        Path(target).write_text("\n".join(paths), "utf-8")
        with mock.patch.object(main_window.QFileDialog, "getOpenFileName", return_value=(target, "")):
            w.load_playlist_action.trigger()

    def test_loading_does_not_start_or_interrupt(self) -> None:
        """Lejátszólista: a betöltés nem indít és nem szakít meg lejátszást, utána az első szám jön"""
        a, b = self.file("a.mp3"), self.file("b.mp3")
        patcher = mock.patch.dict(FakeMPV.files, {a: ("mp3", 2), b: ("mp3", 2)})
        patcher.start()
        self.addCleanup(patcher.stop)
        w, m = self.open_window()
        self.open_list(w, [a, b])
        self.assertEqual((len(w.queue), w.queue_index, m.loads), (2, -1, []))
        w.play_tracks([track("stereo.flac")], 0)
        self.assertTrue(wait_until(lambda: m.current_ao))
        self.open_list(w, [a, b])
        self.assertEqual((m.path, w.queue_index), ("stereo.flac", -1))
        w.next_track()
        self.assertEqual(w.queue_index, 0)
        self.assertTrue(wait_until(lambda: m.path == a and m.current_ao))
        self.open_list(w, [b, a])  # a szóló szám az új listában is benne van
        self.assertEqual(w.queue_index, 1)

    def test_menu_opens_from_the_list_header(self) -> None:
        """Lejátszólista: a ☰ gomb a lista fejlécében nyitja a menüt"""
        w, _m = self.open_window()
        w.playlist_btn.click()
        self.addCleanup(w.playlist_file_menu.close)
        self.assertTrue(w.playlist_file_menu.isVisible())
        self.assertTrue(w.load_playlist_action.isEnabled())

    def test_empty_result_keeps_the_queue(self) -> None:
        """Lejátszólista: ha semmi sem található, a jelenlegi lista megmarad"""
        w, _m = self.open_window()
        w._playlist_insert([track("x")])
        with mock.patch.object(main_window.QMessageBox, "information") as info:
            self.open_list(w, ["nincs.mp3"])
        self.assertIn("nincs.mp3", info.call_args.args[2])
        self.assertEqual([t["path"] for t in w.queue], ["x"])

    def test_save_adds_suffix_of_the_chosen_format(self) -> None:
        """Lejátszólista: kiterjesztés nélkül a választott formátum dönt, üres lista nem menthető"""
        w, _m = self.open_window()
        w._playlist_clear()
        self.assertFalse(w.save_playlist_action.isEnabled())
        w._playlist_insert([track(self.file("a.mp3"))])
        for chosen, suffix in (("PLS (*.pls)", ".pls"), ("M3U (*.m3u)", ".m3u")):
            target = str(self.dir / "Best of 2.0")
            with mock.patch.object(main_window.QFileDialog, "getSaveFileName", return_value=(target, chosen)):
                w.save_playlist_action.trigger()
            self.assertEqual(len(playlist_file.parse(target + suffix)), 1)


# az örökölt főablak-tesztek a saját moduljukban futnak
for _name in [n for n in dir(_Window) if n.startswith("test_")]:
    setattr(PlaylistFileTest, _name, None)
del _Window
