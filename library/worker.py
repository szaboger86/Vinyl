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


MAX_ERRORS_IN_ROW = 3  # ennyi egymást követő hálózati hiba után a borítókeresés leáll


class CoverStats:
    def __init__(self) -> None:
        self.saved = 0  # letöltött és elmentett borító
        self.not_found = 0  # nincs biztos találat: megjelölve
        self.failed = 0  # nem sikerült (lassú válasz, írásvédett mappa …): legközelebb újra
        self.offline = False  # megszakadt: nincs hálózat


class CoverSearchWorker(QThread):
    """Borító keresése azokhoz az albummappákhoz, amelyekben nincs kép, és a zenefájlokba
    sincs beágyazva. A „nincs találat” jelölésűeket kihagyja; amihez most sincs biztos
    találat, azt megjelöli. Csak a biztos találatot menti el (lásd coverart.is_confident)."""

    progress = Signal(int, int, str)  # kész, összes, album
    finished_search = Signal(object)  # CoverStats

    def __init__(self) -> None:
        super().__init__()
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        from library import coverart, webinfo
        from library.covers import embedded_cover, find_cover

        stats = CoverStats()
        lib = Library()
        try:
            misses = lib.cover_misses()
            todo = [(d, artist, album) for d, artist, album, _y, _n, sample in lib.album_dirs()
                    if d not in misses and os.path.isdir(d)
                    and not find_cover(d) and not embedded_cover(sample)]
            LOG.info("Borítókeresés: %d album borító nélkül", len(todo))
            errors_in_row = 0
            for i, (directory, artist, album) in enumerate(todo, 1):
                if self._stop:
                    break
                self.progress.emit(i, len(todo), f"{artist} – {album}")
                try:
                    data = coverart.auto_cover(artist, album)
                    errors_in_row = 0
                except webinfo.Offline as exc:
                    # egy lassú / túlterhelt válasz miatt nem áll le: az album most kimarad
                    # (jelölés nélkül, legközelebb újra próbálja); több egymás után: nincs hálózat
                    errors_in_row += 1
                    stats.failed += 1
                    LOG.info("Borítókeresés: nem érhető el (%s): %s", directory, exc)
                    if errors_in_row >= MAX_ERRORS_IN_ROW:
                        stats.offline = True
                        break
                    continue
                except Exception:  # egy váratlan válasz se állítsa le az egészet
                    LOG.exception("Borítókeresés: váratlan hiba (%s)", directory)
                    stats.failed += 1
                    continue
                if data is None:
                    lib.mark_cover_miss(directory)
                    stats.not_found += 1
                    continue
                try:
                    coverart.save_cover(directory, data)
                    stats.saved += 1
                    LOG.info("Borító mentve: %s", directory)
                except OSError as exc:
                    LOG.warning("A borító nem menthető (%s): %s", directory, exc)
                    stats.failed += 1
        finally:
            lib.close()
        self.finished_search.emit(stats)
