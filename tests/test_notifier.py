"""Értesítések: mely eseménynél, milyen tartalommal; és a natív küldés sorba állítása."""

import unittest
from unittest import mock

from tests.base import spin, wait_until
from tests.test_main_window import MainWindowTest as _Base, track
from ui import main_window, notifier
from ui.settings_dialog import SettingsDialog


class NotificationTest(_Base):
    def setUp(self) -> None:
        super().setUp()
        for key in ("options/notify_track", "notify/pause", "notify/resume"):
            self.settings.remove(key)  # az alapértékek érvényesek
        self.active = None  # van-e előtérben lévő ablak
        patcher = mock.patch.object(main_window.QApplication, "activeWindow", lambda: self.active)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_playing(self):
        w, m = self.open_window()
        self.sent: list[tuple] = []
        w.notifier.notify = lambda title, body, icon="", progress=None, transient=False: \
            self.sent.append((title, body, bool(icon), progress)) or True
        w.play_tracks([track("stereo.flac")], 0)
        self.assertTrue(wait_until(lambda: m.current_ao))
        return w

    def test_events(self) -> None:
        """Értesítés: számváltás, szünet, folytatás – borítóval; a hangerő alapból nem"""
        w = self.open_playing()
        w.toggle_play()
        w.toggle_play()
        w.vol_slider.setValue(30)
        spin(200)
        now = "stereo.flac — Előadó"
        self.assertEqual(self.sent, [("stereo.flac", "Előadó — Album", True, None),
                                     ("Szüneteltetve", now, True, None), ("Folytatás", now, True, None)])

    def test_switched_off_or_in_foreground(self) -> None:
        """Értesítés: kikapcsolt eseménynél és előtérben lévő ablaknál nincs"""
        self.settings.setValue("notify/pause", False)
        w = self.open_playing()
        self.sent.clear()
        w.toggle_play()
        self.assertEqual(self.sent, [])
        self.active = w
        w.toggle_play()
        self.assertEqual(self.sent, [])
        self.settings.setValue("notify/foreground", True)
        w.toggle_play()
        w.toggle_play()
        self.assertEqual([s[0] for s in self.sent], ["Folytatás"])  # a szünet külön ki van kapcsolva

    def test_volume_is_coalesced(self) -> None:
        """Értesítés: gyors hangerőváltásnál egy, a végső értékkel"""
        self.settings.setValue("notify/volume", True)
        w = self.open_playing()
        self.active = w
        self.sent.clear()
        for value in (20, 30, 40):
            w.vol_slider.setValue(value)
        spin(200)
        w.mute_btn.click()
        spin(200)
        self.assertEqual([(s[0], s[3]) for s in self.sent], [("Hangerő: 40%", 40), ("Némítva", 0)])

    def test_settings_page(self) -> None:
        """Beállítások → Értesítések: alapértékek és mentés"""
        previews = []
        dialog = SettingsDialog(self.settings, True, page="Értesítések",
                                preview_notify=lambda *choice: previews.append(choice))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual({k: cb.isChecked() for k, cb in dialog.notify_cbs.items()},
                         {"track": True, "pause": True, "resume": True, "volume": False})
        self.assertTrue(dialog.native_rb.isChecked())
        self.assertFalse(dialog.style_rbs["pill"].isEnabled())  # natívnál a megjelenés nem választható
        dialog.builtin_rb.setChecked(True)
        self.assertTrue(dialog.style_rbs["pill"].isEnabled())
        dialog.style_rbs["pill"].setChecked(True)
        self.assertFalse(dialog.style_rbs["card"].isChecked())
        self.assertTrue(dialog.builtin_rb.isChecked())
        dialog.position_cb.setCurrentIndex(dialog.position_cb.findData("top-center"))
        dialog.notify_preview_btn.click()
        self.assertEqual(previews, [(True, "pill", "top-center")])
        self.assertIsNone(self.settings.value("notify/type"))  # az előnézet nem ment
        dialog.notify_cbs["track"].setChecked(False)
        self.assertFalse(dialog.notify_front_cb.isChecked())
        dialog.notify_front_cb.setChecked(True)
        dialog.accept()
        self.assertEqual(self.settings.value("notify/type"), "builtin")
        w, _m = self.open_window()
        self.assertEqual((w.notifier.builtin, w.notifier.style, w.notifier.position),
                         (True, "pill", "top-center"))
        self.assertFalse(notifier.enabled(self.settings, "track"))
        self.assertTrue(self.settings.value("notify/foreground", False, type=bool))

    def test_preview_uses_the_unsaved_choice(self) -> None:
        """Értesítés: az előnézet a választottat mutatja, a mentett beállítás marad"""
        w, _m = self.open_window()
        shown = []
        n = w.notifier
        n._show_popup = lambda title, *_a: shown.append((title, n.style, n.position)) or True
        w._preview_notification(True, "poster", "bottom-left")
        self.assertEqual(shown, [("A szám címe", "poster", "bottom-left")])
        self.assertEqual((n.builtin, n.style, n.position), (False, "card", "bottom-right"))


# az örökölt főablak-tesztek ne fussanak le még egyszer
for _name in [n for n in dir(_Base) if n.startswith("test_")]:
    setattr(NotificationTest, _name, None)
del _Base


class NotifierTest(unittest.TestCase):
    def test_popup_failure_falls_back_to_native(self) -> None:
        """Értesítés: ha a beépített ablak nem indul el, a rendszeré jön"""
        n = notifier.Notifier()
        self.addCleanup(n.shutdown)
        n.builtin = True
        native = []
        n._send_native = lambda *args: native.append(args) or True
        with mock.patch.dict(notifier.os.environ, DISPLAY=":0"), \
                mock.patch.object(notifier.sys, "executable", "/nincs/ilyen"), self.assertLogs("vinyl.ui"):
            n.notify("Cím", "Szöveg")
            self.assertTrue(wait_until(lambda: native))
        self.assertEqual(native[0][:2], ("Cím", "Szöveg"))
        n.notify("Másik", "Szöveg")
        self.assertEqual(native[-1][0], "Másik")
