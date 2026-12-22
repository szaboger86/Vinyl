"""Duplikátumok a lejátszási listában: keresés, választás, törlés a Lomtárba."""

import os
import tempfile
from pathlib import Path
from unittest import mock

from PySide6.QtCore import Qt

from library import duplicates
from tests.base import wait_until
from tests.test_main_window import MainWindowTest as _Base, track
from ui import main_window
from ui.duplicates_panel import DuplicatesPanel


class DuplicatesTest(_Base):
    def setUp(self) -> None:
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def song(self, name: str, title: str = "Cím", size: int = 100, **more) -> dict:
        (self.dir / name).write_bytes(b"x" * size)
        return {**track(str(self.dir / name)), "title": title, **more}

    def apply(self, w, trash=False, confirm=True) -> None:
        """Végrehajtás a nyitott duplikátumkeresőben; a Lomtár utánzott."""
        self.trashed = []
        w.duplicates_panel.trash_cb.setChecked(trash)
        with mock.patch.object(w, "_confirm_trash", lambda *_a: confirm), \
                mock.patch.object(main_window.QFile, "moveToTrash",
                                  lambda p: self.trashed.append(os.path.basename(p)) or True):
            w.duplicates_panel.apply_btn.click()

    def is_open(self, w) -> bool:
        return w.top_stack.currentWidget() is w.duplicates_panel

    def queue_names(self, w) -> list[str]:
        return [os.path.basename(t["path"]) for t in w.queue]

    def test_find(self) -> None:
        """Duplikátumok: előadó, cím és album egyezik; a FLAC marad, az eltérő hosszú is"""
        queue = [self.song("a.mp3", "Kör", 900), self.song("a.flac", "KÖR ", 500), self.song("b.mp3", "Kor"),
                 self.song("c.mp3", "Kör", album="Más"), self.song("d.mp3", "Kör", duration=90)]
        groups = duplicates.find(queue)
        self.assertEqual([[(c.fmt, c.keep) for c in g] for g in groups],
                         [[("MP3", False), ("FLAC", True), ("MP3", True)]])

    def test_choice_in_the_panel(self) -> None:
        """Duplikátumok: legalább egy példány marad, a másik formátum választható"""
        groups = duplicates.find([self.song("a.mp3"), self.song("a.flac")])
        panel = DuplicatesPanel()
        panel.load(groups)
        self.addCleanup(panel.deleteLater)
        mp3, flac = (panel.tree.topLevelItem(0).child(i) for i in (0, 1))
        self.assertEqual((mp3.text(1), flac.text(1)), ("MP3", "FLAC"))
        flac.setCheckState(0, Qt.Unchecked)  # az utolsó jelölést levéve a másik marad
        self.assertEqual([os.path.basename(t["path"]) for t in panel.removed()], ["a.flac"])
        flac.setCheckState(0, Qt.Checked)
        self.assertFalse(panel.apply_btn.isEnabled())

    def test_removed_only_from_the_list(self) -> None:
        """Duplikátumok: jelölőnégyzet nélkül a fájlok megmaradnak"""
        w, _m = self.open_window()
        w._playlist_insert([self.song("a.mp3"), self.song("x.mp3", "Más"), self.song("a.flac")])
        w.queue_index = 0  # nem szól: a megtartott párja lesz az aktuális
        w.duplicates_action.trigger()
        self.assertTrue(self.is_open(w))
        self.apply(w)
        self.assertFalse(self.is_open(w))
        self.assertEqual((self.queue_names(w), w.queue_index, self.trashed), (["x.mp3", "a.flac"], 1, []))

    def test_trash(self) -> None:
        """Duplikátumok: Lomtárba csak az kerül, amit a lista már nem használ; Mégse esetén semmi"""
        w, _m = self.open_window()
        flac = self.song("a.flac")
        w._playlist_insert([self.song("a.mp3"), flac, dict(flac)])
        w.duplicates_action.trigger()
        self.apply(w, trash=True, confirm=False)
        self.assertTrue(self.is_open(w))
        self.assertEqual((len(w.queue), self.trashed), (3, []))
        self.apply(w, trash=True)
        self.assertEqual((self.queue_names(w), self.trashed), (["a.flac"], ["a.mp3"]))

    def test_same_file_on_another_path_is_not_trashed(self) -> None:
        """Duplikátumok: más útvonalon elért ugyanaz a fájl nem kerül a Lomtárba"""
        real = self.song("a.mp3")
        (self.dir / "link").symlink_to(self.dir, target_is_directory=True)
        linked = {**real, "path": str(self.dir / "link" / "a.mp3")}
        self.assertEqual(duplicates.trashable([linked], [real]), [])

    def test_sounding_track_stays(self) -> None:
        """Duplikátumok: a most szóló szám marad, akkor is, ha közben ért oda a lejátszás"""
        w, m = self.open_window()
        w.play_tracks([{**track("stereo.flac"), "title": "A"}, {**track("masik.mp3"), "title": "A"}], 0)
        self.assertTrue(wait_until(lambda: m.current_ao))
        w.duplicates_action.trigger()
        self.assertTrue(w.duplicates_panel.groups[0][0].sounding)
        w.next_track()
        self.assertTrue(wait_until(lambda: m.path == "masik.mp3" and m.current_ao))
        self.assertTrue(w.duplicates_panel.groups[0][1].sounding)
        self.apply(w)
        self.assertEqual((self.queue_names(w), w.queue_index), (["stereo.flac", "masik.mp3"], 1))

    def test_long_name_is_fully_visible(self) -> None:
        """Duplikátumok: a hosszú fájlnév több sorba törik, nem vágja le a panel"""
        w, _m = self.open_window()
        w._playlist_insert([self.song("a.mp3"), self.song("nagyon hosszú név " * 6 + ".flac")])
        w.duplicates_action.trigger()
        wait_until(lambda: False, 0.05)
        tree = w.duplicates_panel.tree
        short, long = (tree.visualItemRect(tree.topLevelItem(0).child(i)).height() for i in (0, 1))
        self.assertGreaterEqual(long, short + 2 * tree.fontMetrics().height())

    def test_separate_window(self) -> None:
        """Duplikátumok: külön ablakba és vissza; a választás megmarad, tooltip csak az ablakban van"""
        w, _m = self.open_window()
        w._playlist_insert([self.song("a.mp3"), self.song("a.flac")])
        w.duplicates_action.trigger()
        panel, window = w.duplicates_panel, w.duplicates_window

        def flac():
            return panel.tree.topLevelItem(0).child(1)
        self.assertEqual(flac().toolTip(0), "")
        flac().setCheckState(0, Qt.Unchecked)
        panel.window_btn.click()
        self.assertTrue(window.isVisible() and panel.isVisible())
        self.assertFalse(self.is_open(w))
        self.assertEqual([c.keep for c in panel.groups[0]], [True, False])
        self.assertIn(str(self.dir), flac().toolTip(0))
        panel.window_btn.click()
        self.assertFalse(window.isVisible())
        self.assertTrue(self.is_open(w) and panel.isVisible())
        self.assertEqual(flac().toolTip(0), "")
        panel.window_btn.click()
        window.reject()
        w.duplicates_action.trigger()  # a legutóbbi helyén nyílik
        self.assertTrue(window.isVisible())
        self.apply(w)
        self.assertFalse(window.isVisible())
        self.assertEqual(self.queue_names(w), ["a.flac"])

    def test_follows_the_list_while_open(self) -> None:
        """Duplikátumok: ha közben változik a lista, a választás megmarad; duplikátum nélkül bezárul"""
        w, _m = self.open_window()
        w._playlist_insert([self.song("a.mp3"), self.song("a.flac")])
        w.duplicates_action.trigger()
        w.duplicates_panel.tree.topLevelItem(0).child(1).setCheckState(0, Qt.Unchecked)
        w._playlist_insert([self.song("b.mp3", "Más")])
        self.assertEqual([c.keep for c in w.duplicates_panel.groups[0]], [True, False])
        w._playlist_clear()
        self.assertFalse(self.is_open(w))

    def test_cancel_and_nothing_found(self) -> None:
        """Duplikátumok: Mégse után minden marad; ha nincs mit mutatni, a lista látszik"""
        w, _m = self.open_window()
        w._playlist_insert([self.song("a.mp3")])
        w.duplicates_action.trigger()
        self.assertFalse(self.is_open(w))
        w._playlist_insert([self.song("a.flac")])
        w.duplicates_action.trigger()
        w.duplicates_panel.cancel_btn.click()
        self.assertEqual((self.is_open(w), len(w.queue)), (False, 2))


for _name in [n for n in dir(_Base) if n.startswith("test_")]:  # az örököltek ne fussanak újra
    setattr(DuplicatesTest, _name, None)
del _Base
