"""Asztali értesítés új számnál (KDE-n és más, freedesktop-kompatibilis asztalokon).

A `notify-send` programot hívja (libnotify-bin csomag), mert a Qt saját D-Bus-modulja
ehhez nem használható egyszerűen. Az értesítés azonosítóját megjegyzi, így az új szám
értesítése az előzőt cseréli, nem halmozódik.
"""

import shutil

from PySide6.QtCore import QObject, QProcess


class TrackNotifier(QObject):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._id = 0
        self._procs: list[QProcess] = []

    @property
    def available(self) -> bool:
        return shutil.which("notify-send") is not None

    def notify(self, title: str, body: str, icon_path: str = "") -> bool:
        """Elküldi az értesítést. Hamis, ha nincs notify-send (ilyenkor más módot kell keresni)."""
        if not self.available:
            return False
        args = ["-a", "Vinyl", "-t", "5000", "-p"]  # -p: kiírja az értesítés azonosítóját
        if icon_path:
            args += ["-i", icon_path]
        if self._id:
            args += ["-r", str(self._id)]  # az előzőt cseréli
        args += ["--", title, body]
        proc = QProcess(self)
        proc.finished.connect(lambda _code, _status, p=proc: self._finished(p))
        self._procs.append(proc)
        proc.start("notify-send", args)
        return True

    def _finished(self, proc: QProcess) -> None:
        out = bytes(proc.readAllStandardOutput()).decode(errors="replace").strip()
        if out.isdigit():
            self._id = int(out)
        self._procs.remove(proc)
        proc.deleteLater()
