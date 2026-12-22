"""Eszközök → Borítókezelő: a zenetár albumai (albummappái) borítóállapottal.

A lista albummappánként egy sor: borító (kicsiben), album, előadó, év, a borító forrása
(képfájl a mappában / a zenefájlokba ágyazva / nincs) és a mappa. Szűrhető a borító
nélküliekre. Jobb kattintásra (vagy dupla kattintásra) a borító letölthető a MusicBrainz /
Cover Art Archive találatai közül választva, vagy fájlból választható; a mappa borítóképe a
Lomtárba tehető. A mentett kép mindig <albummappa>/cover.jpg.

Ha az interneten nincs találat, az album „nincs találat” jelölést kap: az automatikus
keresés (Beállítások → Zenetár) ezeket kihagyja; kézzel bármikor újra lehet próbálni.
"""

import hashlib
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import QBuffer, QByteArray, QFile, QIODevice, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library import coverart, webinfo
from library.covers import embedded_cover, find_cover
from library.db import Library, fold
from ui import style
from ui.icons import app_icon
from ui.toast import Toast

ALBUM_COL, ARTIST_COL, YEAR_COL, STATUS_COL, DIR_COL = range(5)
ROW_ROLE = Qt.UserRole  # a sor adatai (dict)
SORT_ROLE = Qt.UserRole + 1  # rendezőkulcs oszloponként
ICON_DONE_ROLE = Qt.UserRole + 2  # a borítóképet már betöltöttük (vagy megpróbáltuk)
LIST_ICON = 40  # a borító mérete a listában
GRID_ICON = 180  # a jelöltek mérete a keresőablakban
THUMB_WORKERS = 6  # ennyi bélyegképet tölt le egyszerre a keresőablak
ICONS_PER_TICK = 20  # ennyi borítót tölt be egy lépésben (a felület közben nem akad)
IMAGE_FILTER = "Képek (*.jpg *.jpeg *.png *.webp *.bmp)"


def _square(reader: QImageReader, size: int) -> QPixmap | None:
    """Kép négyzetesre vágva és kicsinyítve (dekódolás közben, hogy nagy képnél is gyors)."""
    reader.setAutoTransform(True)
    src = reader.size()
    if src.isValid() and min(src.width(), src.height()) > size:
        scale = size / min(src.width(), src.height())
        reader.setScaledSize(QSize(max(round(src.width() * scale), size),
                                   max(round(src.height() * scale), size)))
    img = reader.read()
    if img.isNull():
        return None
    side = min(img.width(), img.height())
    img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side)
    return QPixmap.fromImage(img).scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _pixmap_from_bytes(data: bytes, size: int) -> QPixmap | None:
    buf = QBuffer()
    buf.setData(QByteArray(data))
    buf.open(QIODevice.ReadOnly)
    return _square(QImageReader(buf), size)


def _placeholder(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(QColor(style.BG2))
    return pm


def _offline_text(error: str) -> str:
    """Érthető üzenet a hálózati hibához (a részletek a naplóban)."""
    if "musicbrainz.org" in error and error.startswith(("503", "429")):
        return ("A MusicBrainz most túlterhelt, és nem fogadja a kérést. Próbáld újra pár perc "
                "múlva a Keresés gombbal.")
    if error.startswith("caa:") or "coverartarchive.org" in error or "archive.org" in error:
        return ("A Cover Art Archive most nem válaszol (lassú vagy túlterhelt). Próbáld újra "
                "pár perc múlva a Keresés gombbal.")
    return "Nem érhető el a MusicBrainz / Cover Art Archive. Van internetkapcsolat?"


# ---------- háttérszálak ----------
class _StatusLoader(QObject):
    """Az albumok borítóállapota háttérszálon (a beágyazott kép kereséséhez fájlt kell olvasni)."""

    loaded = Signal(int, object)  # (kérés sorszáma, sorok)

    def __init__(self) -> None:
        super().__init__()
        self._gen = 0

    def load(self) -> int:
        self._gen += 1
        gen = self._gen
        threading.Thread(target=self._run, args=(gen,), name="cover-status", daemon=True).start()
        return gen

    def _run(self, gen: int) -> None:
        lib = Library()  # saját kapcsolat: az SQLite-ot szálanként külön kell nyitni
        try:
            misses = lib.cover_misses()
            rows = []
            for directory, artist, album, year, count, sample in lib.album_dirs():
                if gen != self._gen:
                    return
                available = os.path.isdir(directory)
                file = find_cover(directory) if available else None
                rows.append({"dir": directory, "artist": artist, "album": album, "year": year,
                             "count": count, "sample": sample, "file": file,
                             "embedded": bool(available and not file and embedded_cover(sample)),
                             "miss": directory in misses, "available": available})
        finally:
            lib.close()
        self.loaded.emit(gen, rows)


class _WebFetcher(QObject):
    """A keresőablak hálózati munkái háttérszálon; a régi (felülírt) kérések eredménye elvész."""

    candidates = Signal(int, object)  # (sorszám, [jelölt, …])
    thumb = Signal(int, str, object)  # (sorszám, mbid, kép bájtjai / None)
    search_done = Signal(int, str)  # (sorszám, hibaüzenet vagy "")
    image = Signal(int, object, str)  # (sorszám, kép bájtjai / None, hibaüzenet)

    def __init__(self) -> None:
        super().__init__()
        self._gen = 0

    def _start(self, target, *args) -> int:
        self._gen += 1
        threading.Thread(target=target, args=(self._gen, *args), daemon=True).start()
        return self._gen

    def cancel(self) -> None:
        self._gen += 1

    def search(self, artist: str, album: str) -> int:
        return self._start(self._search, artist, album)

    def download(self, mbid: str) -> int:
        return self._start(self._download, mbid)

    def _search(self, gen: int, artist: str, album: str) -> None:
        try:
            cands = coverart.search(artist, album)
            if gen != self._gen:
                return
            self.candidates.emit(gen, cands)
            # a Cover Art Archive képenként másodpercekig is tölt: párhuzamosan kérjük le őket
            shown, seen, offline = 0, set(), 0
            with ThreadPoolExecutor(max_workers=THUMB_WORKERS) as pool:
                futures = {pool.submit(coverart.thumbnail, c["mbid"]): c["mbid"] for c in cands}
                for fut in as_completed(futures):
                    if gen != self._gen:
                        pool.shutdown(wait=False, cancel_futures=True)
                        return
                    try:
                        data = fut.result()
                    except webinfo.Offline:
                        data, offline = None, offline + 1
                    digest = hashlib.sha1(data).digest() if data else None
                    if digest in seen or shown >= coverart.MAX_CANDIDATES:
                        data = None  # ugyanaz a kép egy másik kiadásnál / már elég van
                    if data:
                        seen.add(digest)
                        shown += 1
                    self.thumb.emit(gen, futures[fut], data)
            if offline and not shown:
                # egy kép sem jött le, de nem mind azért, mert nincs: ez nem „nincs találat”
                raise webinfo.Offline(f"caa: {offline} kép nem jött le a Cover Art Archive-ból")
            self.search_done.emit(gen, "")
        except webinfo.Offline as exc:
            webinfo.LOG.info("Borítókeresés nem érhető el: %s", exc)
            self.search_done.emit(gen, _offline_text(str(exc)))
        except Exception:
            webinfo.LOG.exception("Borítókeresés: váratlan hiba")
            self.search_done.emit(gen, "Váratlan hiba a keresés közben (részletek a naplóban).")

    def _download(self, gen: int, mbid: str) -> None:
        try:
            data = coverart.full_image(mbid)
            self.image.emit(gen, data, "" if data else "A borító nem tölthető le.")
        except webinfo.Offline as exc:
            webinfo.LOG.info("Borító letöltése sikertelen: %s", exc)
            self.image.emit(gen, None, "A borító most nem tölthető le: " + _offline_text(str(exc)))


# ---------- keresőablak: borító választása a találatok közül ----------
class CoverSearchDialog(QDialog):
    """Találatok a MusicBrainz / Cover Art Archive-ból; a kiválasztott kép cover.jpg lesz."""

    def __init__(self, library: Library, row: dict, parent=None) -> None:
        super().__init__(parent)
        self.library = library
        self.row = row
        self.saved_path = ""
        self._gen = 0
        self._items: dict[str, QListWidgetItem] = {}
        self._fetcher = _WebFetcher()
        self._fetcher.candidates.connect(self._on_candidates)
        self._fetcher.thumb.connect(self._on_thumb)
        self._fetcher.search_done.connect(self._on_search_done)
        self._fetcher.image.connect(self._on_image)

        self.setWindowTitle("Borító letöltése")
        self.resize(860, 620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)

        form = QHBoxLayout()
        self.artist_edit = QLineEdit(row["artist"])
        self.artist_edit.setPlaceholderText("Előadó")
        self.album_edit = QLineEdit(coverart.search_title(row["artist"], row["album"]))
        self.album_edit.setPlaceholderText("Album")
        self.search_btn = QPushButton("Keresés")
        self.search_btn.clicked.connect(self._search)
        for edit in (self.artist_edit, self.album_edit):
            edit.returnPressed.connect(self._search)
        form.addWidget(QLabel("Előadó:"))
        form.addWidget(self.artist_edit, 1)
        form.addWidget(QLabel("Album:"))
        form.addWidget(self.album_edit, 1)
        form.addWidget(self.search_btn)
        lay.addLayout(form)

        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setIconSize(QSize(GRID_ICON, GRID_ICON))
        self.grid.setGridSize(QSize(GRID_ICON + 28, GRID_ICON + 78))
        self.grid.setWordWrap(True)
        self.grid.setSpacing(6)
        self.grid.itemSelectionChanged.connect(self._update_buttons)
        self.grid.itemDoubleClicked.connect(lambda _it: self._save())
        lay.addWidget(self.grid, 1)

        if row.get("file"):
            name = os.path.basename(row["file"])
            note = QLabel(
                f"A mappában már van borító ({name}). " + (
                    "A mentéskor a régi a Lomtárba kerül." if name.lower().startswith("cover.")
                    else "A mentett cover.jpg elsőbbséget kap, a régi kép a helyén marad."))
            note.setObjectName("dim")
            note.setWordWrap(True)
            lay.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.save_btn = QPushButton("Mentés cover.jpg néven")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._save)
        cancel = QPushButton("Mégse")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(self.save_btn)
        buttons.addWidget(cancel)
        lay.addLayout(buttons)

        self.toast = Toast(self, anchor=self.grid)
        self._update_buttons()
        QTimer.singleShot(0, self._search)

    def _update_buttons(self) -> None:
        item = self.grid.currentItem()
        self.save_btn.setEnabled(bool(item and item.isSelected() and not item.isHidden()))

    def _search(self) -> None:
        artist, album = self.artist_edit.text().strip(), self.album_edit.text().strip()
        if not album:
            self.toast.show_message("Add meg az album címét.", "warning", 4000)
            return
        self.grid.clear()
        self._items.clear()
        self.toast.show_message("Keresés a MusicBrainzen…", "info", 0)
        self._gen = self._fetcher.search(artist, album)
        self._update_buttons()

    def _on_candidates(self, gen: int, cands: list) -> None:
        if gen != self._gen:
            return
        placeholder = QIcon(_placeholder(GRID_ICON))
        for cand in cands:
            details = " · ".join(x for x in (cand["date"][:4], cand["country"], cand["format"]) if x)
            item = QListWidgetItem(placeholder, f"{cand['title']}\n{cand['artist']}\n{details}")
            item.setToolTip(f"{cand['title']}\n{cand['artist']}\n{details}\n"
                            f"Egyezés: {cand['score']}%")
            item.setData(Qt.UserRole, cand["mbid"])
            self.grid.addItem(item)
            item.setHidden(True)  # amíg nem tudjuk, van-e borítója (csak a listában hat)
            self._items[cand["mbid"]] = item
        if cands:
            self.toast.show_message(f"{len(cands)} kiadás – a borítók betöltése…", "info", 0)

    def _on_thumb(self, gen: int, mbid: str, data) -> None:
        item = self._items.get(mbid)
        if gen != self._gen or item is None or not data:
            return
        pm = _pixmap_from_bytes(data, GRID_ICON)
        if pm is None:
            return
        item.setIcon(QIcon(pm))
        item.setHidden(False)
        if self.grid.currentItem() is None:
            self.grid.setCurrentItem(item)

    def _visible_count(self) -> int:
        return sum(not self.grid.item(i).isHidden() for i in range(self.grid.count()))

    def _on_search_done(self, gen: int, error: str) -> None:
        if gen != self._gen:
            return
        if error:
            self.toast.show_message(error, "error")
            return
        for i in reversed(range(self.grid.count())):  # a borító nélküli kiadások kikerülnek
            if self.grid.item(i).isHidden():
                self.grid.takeItem(i)
        n = self._visible_count()
        if n:
            self.toast.show_message(f"{n} borító. Válaszd ki a megfelelőt, és mentsd el "
                                    "(dupla kattintással is).", "success")
        else:
            self.library.mark_cover_miss(self.row["dir"])
            self.row["miss"] = True
            self.toast.show_message("Nincs találat. Az album megjelölve: az automatikus "
                                    "keresés kihagyja. Próbáld más előadó- vagy albumnévvel.",
                                    "neutral")
        self._update_buttons()

    def _save(self) -> None:
        item = self.grid.currentItem()
        if item is None or item.isHidden():
            return
        self.save_btn.setEnabled(False)
        self.search_btn.setEnabled(False)
        self.toast.show_message("A borító letöltése…", "info", 0)
        self._gen = self._fetcher.download(item.data(Qt.UserRole))

    def _on_image(self, gen: int, data, error: str) -> None:
        if gen != self._gen:
            return
        self.search_btn.setEnabled(True)
        if not data:
            self.toast.show_message(error, "error")
            self._update_buttons()
            return
        try:
            self.saved_path = coverart.save_cover(self.row["dir"], data)
        except OSError as exc:
            self.toast.show_message(f"A borító nem menthető: {exc}", "error")
            self._update_buttons()
            return
        self.library.clear_cover_miss([self.row["dir"]])
        self.accept()

    def done(self, result: int) -> None:  # noqa: D102
        self._fetcher.cancel()  # a futó szál eredménye már nem érdekes
        super().done(result)


# ---------- a borítókezelő ablak ----------
class _Item(QTreeWidgetItem):
    """Kis- és nagybetűtől, ékezettől független rendezés; az év szám szerint."""

    def __lt__(self, other) -> bool:  # noqa: D105
        col = self.treeWidget().sortColumn() if self.treeWidget() else 0
        return (self.data(col, SORT_ROLE) or "") < (other.data(col, SORT_ROLE) or "")


class CoverManagerWindow(QWidget):
    covers_changed = Signal()  # borító került a lemezre / a Lomtárba
    auto_requested = Signal()  # „Hiányzók keresése az interneten”
    auto_stop_requested = Signal()

    def __init__(self, library: Library, settings, parent=None) -> None:
        super().__init__(parent, Qt.Window)
        self.library = library
        self._settings = settings
        self._rows: list[dict] = []
        self._gen = 0
        self._auto_running = False
        self._icon_queue: list[QTreeWidgetItem] = []
        self._icon_timer = QTimer(self)
        self._icon_timer.setInterval(0)
        self._icon_timer.timeout.connect(self._load_icons)
        self._loader = _StatusLoader()
        self._loader.loaded.connect(self._on_loaded)

        self.setWindowTitle("Vinyl – Borítókezelő")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(620, 360)
        self.resize(900, 620)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(12)
        title = QLabel("Borítókezelő")
        title.setObjectName("title")
        self.summary = QLabel()
        self.summary.setObjectName("dim")
        head.addWidget(title)
        head.addWidget(self.summary)
        head.addStretch(1)
        self.only_missing = QCheckBox("Csak a borító nélküliek")
        self.only_missing.setChecked(settings.value("covers/only_missing", True, type=bool))
        self.only_missing.toggled.connect(self._filter_changed)
        head.addWidget(self.only_missing)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Szűrés — előadó, album, mappa…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMinimumWidth(220)
        self.filter_edit.setMaximumWidth(300)
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        head.addWidget(self.filter_edit)
        lay.addLayout(head)

        self.tree = QTreeWidget()
        self.tree.setProperty("card", True)
        self.tree.setHeaderLabels(["Album", "Előadó", "Év", "Borító", "Mappa"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QSize(LIST_ICON, LIST_ICON))
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(ARTIST_COL, Qt.AscendingOrder)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(lambda item, _c: self._download(item))
        header = self.tree.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.resizeSection(ALBUM_COL, 260)
        header.resizeSection(ARTIST_COL, 190)
        header.resizeSection(YEAR_COL, 60)
        header.resizeSection(STATUS_COL, 150)
        lay.addWidget(self.tree, 1)

        bottom = QHBoxLayout()
        hint = QLabel("Jobb kattintás egy albumon: borító letöltése, kép választása fájlból, "
                      "borító törlése. Dupla kattintás: letöltés. A kép cover.jpg néven kerül "
                      "az album mappájába.")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        bottom.addWidget(hint, 1)
        self.auto_btn = QPushButton("Hiányzók keresése az interneten")
        self.auto_btn.setToolTip(
            "A borító nélküli albumokhoz (a „nincs találat” jelölésűek kivételével) megkeresi "
            "és elmenti a borítót – csak a biztos találatot, kérdés nélkül.")
        self.auto_btn.clicked.connect(self._auto_clicked)
        bottom.addWidget(self.auto_btn)
        lay.addLayout(bottom)
        self.toast = Toast(self, anchor=self.tree)

        geometry = settings.value("covers/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        state = settings.value("covers/header")
        if state:
            header.restoreState(state)

    # ---------- feltöltés ----------
    def refresh(self) -> None:
        """Az albumok és borítóállapotuk újraolvasása (háttérszálon)."""
        if not self._rows:
            self.summary.setText("Betöltés…")
        self._gen = self._loader.load()

    def _on_loaded(self, gen: int, rows: list) -> None:
        if gen != self._gen:
            return
        selected = {it.data(0, ROW_ROLE)["dir"] for it in self.tree.selectedItems()}
        scroll = self.tree.verticalScrollBar().value()
        self._rows = rows
        self._icon_timer.stop()
        self._icon_queue = []
        placeholder = QIcon(_placeholder(LIST_ICON))
        self.tree.setUpdatesEnabled(False)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for row in rows:
            item = _Item()
            self._fill_item(item, row)
            item.setIcon(ALBUM_COL, placeholder)
            self.tree.addTopLevelItem(item)
            item.setSelected(row["dir"] in selected)
        self.tree.setSortingEnabled(True)
        self.tree.setUpdatesEnabled(True)
        self._apply_filter()
        QTimer.singleShot(0, lambda: self.tree.verticalScrollBar().setValue(scroll))

    @staticmethod
    def _status_text(row: dict) -> str:
        if not row["available"]:
            return "Nem elérhető"
        if row["file"]:
            return os.path.basename(row["file"])
        if row["embedded"]:
            return "Beágyazott"
        return "Nincs · nincs találat" if row["miss"] else "Nincs"

    def _fill_item(self, item: QTreeWidgetItem, row: dict) -> None:
        texts = [row["album"], row["artist"], str(row["year"] or ""), self._status_text(row),
                 row["dir"]]
        for col, text in enumerate(texts):
            item.setText(col, text)
            item.setData(col, SORT_ROLE, fold(text) if col != YEAR_COL else
                         f"{row['year'] or 9999:04d}")
        item.setData(0, ROW_ROLE, row)
        item.setToolTip(ALBUM_COL, f"{row['album']}\n{row['artist']} · {row['count']} szám")
        item.setToolTip(DIR_COL, row["dir"])
        tips = {"Beágyazott": "A mappában nincs képfájl, de a zenefájlokban van borító.",
                "Nem elérhető": "A mappa nem érhető el (pl. lecsatolt külső lemez)."}
        status = self._status_text(row)
        item.setToolTip(STATUS_COL, tips.get(status, row["file"] or (
            "Az interneten korábban nem volt találat: az automatikus keresés kihagyja."
            if row["miss"] else "Nincs borító.")))
        missing = not row["file"] and not row["embedded"]
        color = QColor(style.MISSING) if missing and row["available"] else QColor(style.TEXT2)
        item.setForeground(STATUS_COL, color)

    def _row_has_cover(self, row: dict) -> bool:
        return bool(row["file"] or row["embedded"])

    def _filter_changed(self, on: bool) -> None:
        self._settings.setValue("covers/only_missing", on)
        self._apply_filter()

    def _apply_filter(self) -> None:
        words = fold(self.filter_edit.text()).split()
        only_missing = self.only_missing.isChecked()
        shown = without = 0
        self._icon_queue = []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            row = item.data(0, ROW_ROLE)
            has = self._row_has_cover(row)
            without += not has
            hay = fold(f"{row['artist']} {row['album']} {row['dir']}")
            visible = all(w in hay for w in words) and not (only_missing and has)
            item.setHidden(not visible)
            if visible:
                shown += 1
                if has and not item.data(0, ICON_DONE_ROLE):
                    self._icon_queue.append(item)
        total = len(self._rows)
        text = f"{total} album  ·  {without} borító nélkül"
        if shown != total:
            text += f"  ·  {shown} látszik"
        self.summary.setText(text)
        if self._icon_queue:
            self._icon_timer.start()

    def _load_icons(self) -> None:
        """A borítók betöltése kis adagokban, hogy a lista közben görgethető maradjon."""
        batch, self._icon_queue = self._icon_queue[:ICONS_PER_TICK], self._icon_queue[ICONS_PER_TICK:]
        for item in batch:
            row = item.data(0, ROW_ROLE)
            pm = None
            if row["file"]:
                pm = _square(QImageReader(row["file"]), LIST_ICON)
            elif row["embedded"]:
                data = embedded_cover(row["sample"])
                pm = _pixmap_from_bytes(data, LIST_ICON) if data else None
            if pm is not None:
                item.setIcon(ALBUM_COL, QIcon(pm))
            item.setData(0, ICON_DONE_ROLE, True)  # már próbáltuk: nem töltjük újra
        if not self._icon_queue:
            self._icon_timer.stop()

    # ---------- műveletek ----------
    def _selected_rows(self) -> list[dict]:
        return [it.data(0, ROW_ROLE) for it in self.tree.selectedItems() if not it.isHidden()]

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            self.tree.setCurrentItem(item)
        rows = self._selected_rows()
        if not rows:
            return
        one = rows[0] if len(rows) == 1 else None
        menu = QMenu(self)
        dl = menu.addAction("Borító letöltése (MusicBrainz / Cover Art Archive)…")
        dl.setEnabled(bool(one and one["available"]))
        dl.triggered.connect(lambda: self._download_row(one))
        pick = menu.addAction("Kép kiválasztása fájlból…")
        pick.setEnabled(bool(one and one["available"]))
        pick.triggered.connect(lambda: self._pick_file(one))
        with_file = [r for r in rows if r["file"] and r["available"]]
        what = f" ({len(with_file)} album)" if len(with_file) > 1 else ""
        delete = menu.addAction(f"Borító törlése (Lomtárba)…{what}")
        delete.setEnabled(bool(with_file))
        if one and not one["file"] and one["embedded"]:
            delete.setToolTip("A zenefájlokba ágyazott borítót a Tag szerkesztőben lehet törölni.")
        delete.triggered.connect(lambda: self._delete(with_file))
        marked = [r for r in rows if r["miss"]]
        if marked:
            menu.addSeparator()
            menu.addAction("„Nincs találat” jelölés törlése"
                           + (f" ({len(marked)} album)" if len(marked) > 1 else "")).triggered.connect(
                lambda: self._clear_marks(marked))
        menu.addSeparator()
        open_dir = menu.addAction("Mappa megnyitása a fájlkezelőben")
        open_dir.setEnabled(bool(one and one["available"]))
        open_dir.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(one["dir"])))
        menu.setToolTipsVisible(True)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _download(self, item: QTreeWidgetItem) -> None:
        self._download_row(item.data(0, ROW_ROLE))

    def _download_row(self, row: dict | None) -> None:
        if row is None or not row["available"]:
            return
        dialog = CoverSearchDialog(self.library, row, self)
        accepted = dialog.exec()
        if accepted:
            self._changed(f"Borító mentve: {row['artist']} – {row['album']}")
        elif row["miss"]:
            self.refresh()  # a „nincs találat” jelölés látsszon

    def _pick_file(self, row: dict | None) -> None:
        if row is None:
            return
        start = self._settings.value("covers/last_dir", row["dir"])
        path, _f = QFileDialog.getOpenFileName(self, "Borító kiválasztása", start, IMAGE_FILTER)
        if not path:
            return
        self._settings.setValue("covers/last_dir", os.path.dirname(path))
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(
                os.path.join(row["dir"], coverart.COVER_NAME)):
            return  # a mappa saját cover.jpg-je: nincs mit tenni
        if row["file"] and not self._confirm(
                "Kép kiválasztása fájlból",
                f"A mappában már van borító ({os.path.basename(row['file'])}). "
                "Lecseréled a kiválasztott képre?"
                + ("\n\nA régi a Lomtárba kerül."
                   if os.path.basename(row["file"]).lower().startswith("cover.") else "")):
            return
        try:
            with open(path, "rb") as f:
                coverart.save_cover(row["dir"], f.read())
        except OSError as exc:
            self.toast.show_message(f"A borító nem menthető: {exc}", "error")
            return
        self.library.clear_cover_miss([row["dir"]])
        self._changed(f"Borító mentve: {row['artist']} – {row['album']}")

    def _delete(self, rows: list[dict]) -> None:
        if not rows:
            return
        names = "\n".join(f"•  {r['artist']} – {r['album']}: {os.path.basename(r['file'])}"
                          for r in rows[:12])
        if len(rows) > 12:
            names += f"\n…és még {len(rows) - 12} album"
        if not self._confirm("Borító törlése",
                             f"A Lomtárba helyezed ezt a(z) {len(rows)} borítóképet?\n\n{names}\n\n"
                             "A Lomtárból visszaállíthatók.", "Áthelyezés a Lomtárba"):
            return
        failed = [r for r in rows if not QFile.moveToTrash(r["file"])]
        done = len(rows) - len(failed)
        self._changed(f"{done} borítókép a Lomtárba került." if done else "")
        if failed:
            self.toast.show_message(
                f"{len(failed)} képet nem sikerült a Lomtárba helyezni (pl. nincs írási jog):\n"
                + "\n".join(os.path.basename(r["file"]) for r in failed[:5]), "error")

    def _clear_marks(self, rows: list[dict]) -> None:
        self.library.clear_cover_miss([r["dir"] for r in rows])
        self.refresh()

    def _confirm(self, title: str, text: str, yes: str = "Igen") -> bool:
        box = QMessageBox(QMessageBox.Question, title, text,
                          QMessageBox.Yes | QMessageBox.Cancel, self)
        box.button(QMessageBox.Yes).setText(yes)
        box.button(QMessageBox.Cancel).setText("Mégse")
        box.setDefaultButton(QMessageBox.Yes)
        return box.exec() == QMessageBox.Yes

    def _changed(self, message: str = "") -> None:
        """Borító került a lemezre vagy a Lomtárba: a főablak és ez a lista is frissüljön."""
        self.covers_changed.emit()
        self.refresh()
        if message:
            self.toast.show_message(message, "success")

    # ---------- automatikus keresés (a főablak futtatja) ----------
    def _auto_clicked(self) -> None:
        if self._auto_running:
            self.auto_stop_requested.emit()
        else:
            self.auto_requested.emit()

    def set_auto_state(self, running: bool, text: str = "", kind: str = "") -> None:
        """Az automatikus keresés állapota. Futás közben kék toast marad kint (frissülő
        számlálóval), a végén az eredmény: kind = success / warning / error."""
        self._auto_running = running
        self.auto_btn.setText("Keresés leállítása" if running else "Hiányzók keresése az interneten")
        if running:
            self.toast.show_message(text, "info", 0)
        elif text:
            self.toast.show_message(text, kind or "info")
        else:
            self.toast.dismiss()

    # ---------- ablak ----------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._settings.setValue("covers/geometry", self.saveGeometry())
        self._settings.setValue("covers/header", self.tree.header().saveState())
        super().hideEvent(event)
