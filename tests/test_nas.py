"""A NAS fül: mappák listázása, alfülek, csatolás és a számlista (a NAS helyett ideiglenes mappa)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from library import nas
from tests.base import APP, wait_until  # noqa: F401  (a Qt-alkalmazás)
from tests.test_main_window import WindowTestCase
from ui.nas_panel import NasSide


def make_tree(root: Path) -> None:
    """A NAS Audió mappájának kicsinyített mása."""
    for rel in ("MP3/ABBA/Gold/01 Dancing Queen.mp3", "MP3/ABBA/Gold/02 Waterloo.mp3",
                "MP3/ABBA/Gold/._01 Dancing Queen.mp3", "MP3/ABBA/Gold/borito.txt",
                "DTS 6 ch (MKA)/ABBA - 2008 - Gold/2008 - Gold (DTS 5.1 24-48).mka",
                "Mesejátékok/Mese.mp3", "FLAC/egy.flac"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")


def fake_tags(path, _root=None) -> dict:
    return {"title": Path(path).stem.upper(), "artist": "Előadó", "group_artist": "Előadó",
            "album": "Album", "duration": 61.0}


class NasLibraryTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        make_tree(self.root)

    def test_list_dir_skips_mac_files_and_non_audio(self) -> None:
        """NAS: a mappalista kihagyja a „._” és a nem zene fájlokat"""
        dirs, files = nas.list_dir(str(self.root / "MP3/ABBA/Gold"))
        self.assertEqual(dirs, [])
        self.assertEqual([os.path.basename(f) for f in files], ["01 Dancing Queen.mp3", "02 Waterloo.mp3"])

    def test_folder_files_collects_from_subfolders(self) -> None:
        """NAS: saját szám nélküli mappánál az almappák számai jönnek"""
        files, recursive = nas.folder_files(str(self.root / "MP3"))
        self.assertTrue(recursive)
        self.assertEqual(len(files), 2)
        self.assertEqual(nas.folder_files(str(self.root / "MP3"), deep=False), ([], False))
        with mock.patch.object(nas, "MAX_FOLDER_FILES", 1):
            self.assertEqual(len(nas.folder_files(str(self.root / "MP3"))[0]), 1)

    def test_missing_tab_folders(self) -> None:
        """NAS: figyelmeztetés, ha a kiválasztott mappában nincsenek meg az alfülek mappái"""
        self.assertEqual(nas.missing_tab_folders(str(self.root)), [])
        self.assertEqual(nas.missing_tab_folders(str(self.root / "MP3")), ["DTS 6 ch (MKA)", "Mesejátékok"])

    def test_is_nas_path(self) -> None:
        """NAS: a GVfs-útvonal felismerése"""
        self.assertTrue(nas.is_nas_path(f"{nas.gvfs_dir()}/smb-share:server=x,share=y/a.mp3"))
        self.assertFalse(nas.is_nas_path("/home/zene/a.mp3"))

    def test_mount_reports_missing_fuse(self) -> None:
        """NAS: gvfs-fuse nélkül érthető hibaüzenet"""
        with mock.patch.object(nas, "gvfs_dir", lambda: self.root / "nincs"), \
                mock.patch.object(nas.shutil, "which", lambda _n: "/usr/bin/gio"):
            result = nas.mount("nas.local", "Volume_1", "Audió")
        self.assertEqual(result.path, "")
        self.assertIn("gvfs-fuse", result.error)

    def test_mount_falls_back_to_last_ip(self) -> None:
        """NAS: ha a név nem érhető el, az utoljára működő IP-vel próbálkozik"""
        gvfs = self.root / "gvfs"
        (gvfs / "smb-share:server=192.168.1.9,share=volume_1/Multimédia1/Audió").mkdir(parents=True)
        tried = []

        def gio(host, _share):
            tried.append(host)
            return "nem található" if host == "nas.local" else ""
        with mock.patch.object(nas, "gvfs_dir", lambda: gvfs), \
                mock.patch.object(nas.shutil, "which", lambda _n: "/usr/bin/gio"), \
                mock.patch.object(nas, "_gio_mount", gio):
            result = nas.mount("nas.local", "Volume_1", "Multimédia1/Audió", last_ip="192.168.1.9")
        self.assertEqual(tried, ["nas.local"])  # az IP-s megosztás már csatolva volt
        self.assertTrue(result.path.endswith("Multimédia1/Audió"), result)
        self.assertEqual(result.error, "")


class NasSideTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        make_tree(self.root)
        self.side = NasSide(nas.DEFAULT_TABS)
        self.addCleanup(self.side.deleteLater)

    def top_children(self) -> list[str]:
        top = self.side.tree.topLevelItem(0)
        return [top.child(i).text(0) for i in range(top.childCount())]

    def test_tabs_split_the_folders(self) -> None:
        """NAS: a Zene fülön nem látszanak a külön fület kapott mappák"""
        self.side.set_root(str(self.root))
        self.assertEqual(self.side.tree.topLevelItemCount(), 1)  # a gyökér felett nincs semmi
        self.assertEqual(self.top_children(), ["FLAC", "MP3"])
        self.side.set_tab(1)
        self.assertEqual(self.side.tree.topLevelItem(0).text(0), "DTS 6 ch")
        self.assertEqual(self.top_children(), ["ABBA - 2008 - Gold"])
        self.side.set_tab(2)
        self.assertEqual(self.top_children(), [])
        self.assertEqual(self.side.current_folder(), str(self.root / "Mesejátékok"))

    def test_subfolders_load_on_expand(self) -> None:
        """NAS: az almappák a kinyitáskor töltődnek be"""
        self.side.set_root(str(self.root))
        mp3 = self.side.tree.topLevelItem(0).child(1)
        self.assertEqual(mp3.childCount(), 0)
        mp3.setExpanded(True)
        self.assertEqual(mp3.child(0).text(0), "ABBA")


class NasWindowTest(WindowTestCase):
    """A főablak NAS füle: csatolás (utánozva), mappaválasztás, számlista."""

    def setUp(self) -> None:
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        make_tree(self.root)
        self.mount_result = nas.MountResult(path=str(self.root), ip="192.168.1.9")
        for patcher in (mock.patch.object(nas, "mount", lambda *_a: self.mount_result),
                        mock.patch.object(nas, "read_tags", fake_tags)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_nas_tab_mounts_and_shows_tracks(self) -> None:
        """NAS: a fülre kattintva csatol, és a mappa számai címkékkel jelennek meg"""
        w, _m = self.open_window()
        w.side_tabs.tabs["nas"].click()
        self.assertTrue(wait_until(lambda: w.nas_side.ready))
        self.assertEqual(self.settings.value("nas/last_ip"), "192.168.1.9")
        self.assertEqual(w.center_pages.currentIndex(), 0)
        # a Zene fül gyökere nem gyűjti össze az egész NAS-t (a DTS mappát sem)
        self.assertEqual(w.track_list.count(), 0)
        self.assertIn("Válassz egy mappát", w.open_meta.text())
        w.nas_side.set_tab(2)  # Mesejátékok
        self.assertTrue(wait_until(lambda: w.track_list.count() == 1
                                   and w.track_list.item(0).data(main_window_role())["title"] == "MESE"))
        self.assertEqual(self.settings.value("nas/tab", type=int), 2)

    def test_nas_unreachable_offers_retry(self) -> None:
        """NAS: ha nem érhető el, az ok és az „Újra” gomb látszik"""
        self.mount_result = nas.MountResult(error="A NAS nem érhető el.")
        w, _m = self.open_window()
        w.side_tabs.tabs["nas"].click()
        self.assertTrue(wait_until(lambda: w._nas_worker is None))
        self.assertFalse(w.nas_side.ready)
        self.assertTrue(w.nas_side.retry_button.isVisibleTo(w.nas_side))
        self.assertIn("nem érhető el", w.nas_side.status_label.text())
        self.assertEqual(w.center_pages.currentIndex(), 2)
        self.mount_result = nas.MountResult(path=str(self.root))
        w.nas_side.retry_button.click()
        self.assertTrue(wait_until(lambda: w.nas_side.ready))


def main_window_role():
    from PySide6.QtCore import Qt
    return Qt.UserRole


AVAHI = ("+;wlp2s0;IPv4;D-LinkShare;Microsoft Windows Network;local\n"
         "=;wlp2s0;IPv4;D-LinkShare;Microsoft Windows Network;local;D-LinkShare.local;192.168.1.241;445;\n"
         "=;wlp2s0;IPv6;D-LinkShare;Microsoft Windows Network;local;D-LinkShare.local;fe80::1;445;\n")
SHARES = ("Disk|P2P|P2P Folder Share\nDisk|Volume_1|\nDisk|Recycle Bin - Volume_1|Recycle\n"
          "IPC|IPC$|IPC Service\nPrinter|lp|USB Printer\n")


class NasDiscoveryTest(unittest.TestCase):
    def test_discover_and_shares(self) -> None:
        """NAS: eszközök felderítése (avahi) és a megosztások listája"""
        outputs = {"avahi-browse": AVAHI, "smbclient": SHARES}
        with mock.patch.object(nas.shutil, "which", lambda n: f"/usr/bin/{n}"), \
                mock.patch.object(nas, "_run", lambda cmd, _t: outputs[cmd[0]]):
            self.assertEqual(nas.discover_devices(),
                             [nas.Device("D-LinkShare", "d-linkshare.local", "192.168.1.241")])
            self.assertEqual(nas.list_shares("d-linkshare.local"), ["P2P", "Volume_1"])

    def test_fix_script(self) -> None:
        """NAS: a javító szkript a hiányzó csomagokat és a helyi hálózatra szűkített ufw-szabályt tartalmazza"""
        checks = [nas.Check("Csomagok", False, fix="packages"), nas.Check("Felderítés", False, fix="ufw")]
        with mock.patch.object(nas, "missing_packages", lambda: ["gvfs-fuse"]), \
                mock.patch.object(nas, "local_subnet", lambda: "192.168.1.0/24"):
            script = nas.fix_script(checks)
        self.assertIn("apt-get install -y gvfs-fuse", script)
        self.assertIn("allow from 192.168.1.0/24 to any port 5353 proto udp", script)
        self.assertIn("allow from 192.168.1.0/24 to any app Samba", script)
        self.assertEqual(nas.fix_script([nas.Check("Elérhetőség", False)]), "")


class NasSettingsTest(WindowTestCase):
    def test_settings_tabs_and_saving(self) -> None:
        """Beállítások → Zenetár: Általános · Helyi · NAS fül, a NAS választás az OK-ra mentődik"""
        from ui.nas_settings import NasBrowseDialog
        from ui.settings_dialog import SettingsDialog
        dialog = SettingsDialog(self.settings, True, page="Zenetár", folders_panel=QLabelStub())
        self.addCleanup(dialog.deleteLater)
        tabs = dialog.lib_tabs
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())], ["Általános", "Helyi", "NAS"])
        self.assertEqual(dialog.nas_panel.host, nas.DEFAULT_HOST)

        def fake_browse(browser):
            browser.device = nas.Device("Másik", "masik.local", "192.168.1.50")
            browser.share = "Zene"
            return True
        with mock.patch.object(NasBrowseDialog, "__init__", lambda self, _p=None: QDialogInit(self)), \
                mock.patch.object(NasBrowseDialog, "exec", fake_browse), \
                mock.patch.object(NasBrowseDialog, "root", property(lambda _s: "Albumok")):
            dialog.nas_panel.browse_btn.click()
        self.assertIn("masik.local", dialog.nas_panel.host_val.text())
        self.assertIsNone(self.settings.value("nas/host"))  # még nem mentett
        dialog.accept()
        self.assertEqual((self.settings.value("nas/host"), self.settings.value("nas/share"),
                          self.settings.value("nas/root"), self.settings.value("nas/last_ip")),
                         ("masik.local", "Zene", "Albumok", "192.168.1.50"))


def QLabelStub():  # noqa: N802 – a mappák paneljének helyén elég egy üres címke
    from PySide6.QtWidgets import QLabel
    return QLabel()


def QDialogInit(dialog):  # noqa: N802
    from PySide6.QtWidgets import QDialog
    QDialog.__init__(dialog)
