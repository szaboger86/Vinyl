"""Háttérszál a beolvasáshoz, hogy az ablak közben ne fagyjon le."""

import logging
import os

from PySide6.QtCore import QThread, Signal

from library.db import Library
from library.scanner import ScanStats, scan_folder

LOG = logging.getLogger("vinyl.library")


class ScanWorker(QThread):
    progress = Signal(int, int, str)  # kész, összes, aktuális fájl
    folder_started = Signal(str)
    finished_scan = Signal(object)  # ScanStats (az összes mappa összegezve)

    def __init__(self, folder_ids: list[int] | None = None) -> None:
        """folder_ids: melyik mappákat olvassa; None = mindet."""
        super().__init__()
        self._ids = folder_ids
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        lib = Library()  # saját kapcsolat: az SQLite-ot szálanként külön kell nyitni
        total = ScanStats()
        try:
            for fid, path in lib.folders():
                if self._ids is not None and fid not in self._ids:
                    continue
                if self._stop:
                    break
                if not os.path.isdir(path):
                    # pl. lecsatolt külső lemez: különben minden száma „eltűntnek” látszana és törlődne
                    LOG.warning("A tármappa nem elérhető, kimarad: %s", path)
                    total.unavailable += 1
                    continue
                self.folder_started.emit(path)
                s = scan_folder(lib, fid, path, self.progress.emit, lambda: self._stop)
                total.new_or_changed += s.new_or_changed
                total.unchanged += s.unchanged
                total.removed += s.removed
                total.unreadable += s.unreadable
        finally:
            lib.close()
        self.finished_scan.emit(total)
