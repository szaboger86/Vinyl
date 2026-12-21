"""Beállítások → Zenetár: a mappák, amelyekből a program az adatbázist feltölti.

Felül a felvett tármappák táblázata (számok, méret, játékidő, szabad hely a lemezen,
elérhető-e), alatta a gombok: mappa felvétele, kivétele a tárból, újraolvasása, megnyitása
a fájlkezelőben. Legalul az összesítés formátumonként. A beolvasást a főablak végzi:
a panel csak jelzésekkel kéri. A változások azonnal érvényesek (nem az OK gombra).
"""

import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library.db import Library

ID_ROLE = Qt.UserRole
AVAILABLE_ROLE = Qt.UserRole + 1
COLUMNS = ("Mappa", "Számok", "Méret", "Játékidő", "Szabad hely", "Állapot")


def fmt_size(size: float) -> str:
    """Bájt -> ember által olvasható méret (1024-es váltószámmal, tizedesvesszővel)."""
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}".replace(".", ",")
        size /= 1024
    return f"{size:.2f} TB".replace(".", ",")


def fmt_hours(seconds: float) -> str:
    """Játékidő: 3 ó 25 p, illetve egy napnál több esetén 2 nap 4 ó."""
    minutes = int(seconds // 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days} nap {hours} ó"
    return f"{hours} ó {minutes} p" if hours else f"{minutes} p"


def _free_space(path: str) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


class ScanIndicator(QWidget):
    """A zenetár beolvasásának állapota: felirat és folyamatjelző sáv.

    Beolvasás közben a sáv a feldolgozott fájlokat mutatja; utána csak az eredmény
    felirata marad (a sáv eltűnik). Üres felirattal és beolvasás nélkül az egész rejtett.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.label = QLabel()
        self.label.setObjectName("dim")
        self.bar = QProgressBar()
        self.bar.setTextVisible(True)
        self.bar.setFormat("%v / %m")
        self.bar.setMaximumWidth(220)
        lay.addWidget(self.label, 1)
        lay.addWidget(self.bar)
        self.show_state(False, "")

    def show_state(self, scanning: bool, text: str, done: int = 0, total: int = 0) -> None:
        self.label.setText(text)
        self.label.setToolTip(text)
        self.bar.setVisible(scanning)
        if scanning:
            self.bar.setRange(0, total)  # 0, 0 = „dolgozik” animáció, amíg nincs fájlszám
            self.bar.setValue(done)
        self.setVisible(scanning or bool(text))


class LibraryFoldersPanel(QWidget):
    add_requested = Signal()  # a főablak nyissa meg a mappa-tallózót
    rescan_requested = Signal(object)  # list[int] a mappák azonosítóival, vagy None = mind
    folder_removed = Signal()  # a tár tartalma megváltozott: a főablak töltse újra

    def __init__(self, library: Library, parent=None) -> None:
        super().__init__(parent)
        self.library = library

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        title = QLabel("Zenetár mappái")
        title.setStyleSheet("font-weight: 600;")
        hint = QLabel("Ezekből a mappákból (és almappáikból) tölti fel a program a zenetár "
                      "adatbázisát. A tárból kivett mappa fájljai a lemezen maradnak. "
                      "A módosítások azonnal érvényesek, nem kell hozzá az OK gomb.")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        lay.addWidget(title)
        lay.addWidget(hint)

        self.table = QTreeWidget()
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHeaderLabels(COLUMNS)
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        header = self.table.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, len(COLUMNS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda *_a: self._open_selected())
        lay.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons2 = QHBoxLayout()
        buttons2.setSpacing(8)
        self.add_btn = QPushButton("Mappa hozzáadása…")
        self.add_btn.clicked.connect(self.add_requested)
        self.remove_btn = QPushButton("Kivétel a tárból")
        self.remove_btn.clicked.connect(self._remove_selected)
        self.rescan_btn = QPushButton("Kijelöltek újraolvasása")
        self.rescan_btn.clicked.connect(
            lambda: self.rescan_requested.emit(self._selected_ids(available_only=True)))
        self.rescan_all_btn = QPushButton("Mind újraolvasása")
        self.rescan_all_btn.clicked.connect(lambda: self.rescan_requested.emit(None))
        self.open_btn = QPushButton("Megnyitás a fájlkezelőben")
        self.open_btn.clicked.connect(self._open_selected)
        for b in (self.add_btn, self.remove_btn, self.open_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        for b in (self.rescan_btn, self.rescan_all_btn):
            buttons2.addWidget(b)
        buttons2.addStretch(1)
        lay.addLayout(buttons)
        lay.addLayout(buttons2)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.formats = QLabel()
        self.formats.setObjectName("dim")
        self.formats.setWordWrap(True)
        lay.addWidget(self.summary)
        lay.addWidget(self.formats)

        lay.addSpacing(4)
        self.indicator = ScanIndicator()
        lay.addWidget(self.indicator)

        self._scanning = False
        self.refresh()

    # ---------- adatok ----------
    def refresh(self) -> None:
        """A táblázat és az összesítés újratöltése az adatbázisból."""
        selected = set(self._selected_ids())
        self.table.clear()
        total_tracks = total_size = total_secs = 0
        for fid, path, tracks, size, secs in self.library.folder_stats():
            available = Path(path).is_dir()
            free = _free_space(path) if available else None
            item = QTreeWidgetItem([
                path,
                str(tracks),
                fmt_size(size),
                fmt_hours(secs),
                fmt_size(free) if free is not None else "–",
                "elérhető" if available else "nem elérhető",
            ])
            item.setData(0, ID_ROLE, fid)
            item.setData(0, AVAILABLE_ROLE, available)
            item.setToolTip(0, path)
            for col in (1, 2, 3, 4):
                item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            if not available:
                item.setToolTip(5, "A mappa most nem érhető el (pl. lecsatolt külső lemez). "
                                   "Újraolvasáskor kimarad, a számai a tárban maradnak.")
                for col in range(len(COLUMNS)):
                    item.setForeground(col, Qt.gray)
            self.table.addTopLevelItem(item)
            if fid in selected:
                item.setSelected(True)
            total_tracks += tracks
            total_size += size
            total_secs += secs

        count = self.table.topLevelItemCount()
        if count:
            self.summary.setText(
                f"Összesen {count} mappa  ·  {total_tracks} szám  ·  {fmt_size(total_size)}"
                f"  ·  {fmt_hours(total_secs)} zene")
        else:
            self.summary.setText("Még nincs mappa a tárban – a „Mappa hozzáadása…” gombbal vehetsz fel.")
        parts = [f"{fmt} {n} db ({fmt_size(size)})" for fmt, n, size in self.library.format_stats()]
        self.formats.setText("Formátumok:  " + "  ·  ".join(parts) if parts else "")
        self._update_buttons()

    def set_scanning(self, scanning: bool, message: str = "", done: int = 0, total: int = 0) -> None:
        """A főablak jelzi a beolvasás állapotát: közben a módosító gombok tiltva."""
        if scanning != self._scanning:
            self._scanning = scanning
            self._update_buttons()
        self.indicator.show_state(scanning, message, done, total)

    # ---------- kijelölés, gombok ----------
    def _selected_items(self) -> list[QTreeWidgetItem]:
        return self.table.selectedItems()

    def _selected_ids(self, available_only: bool = False) -> list[int]:
        return [it.data(0, ID_ROLE) for it in self._selected_items()
                if not available_only or it.data(0, AVAILABLE_ROLE)]

    def _update_buttons(self) -> None:
        items = self._selected_items()
        any_available = any(it.data(0, AVAILABLE_ROLE) for it in items)
        idle = not self._scanning
        self.add_btn.setEnabled(idle)
        self.remove_btn.setEnabled(idle and bool(items))
        self.rescan_btn.setEnabled(idle and any_available)
        self.rescan_all_btn.setEnabled(idle and self.table.topLevelItemCount() > 0)
        self.open_btn.setEnabled(len(items) == 1 and any_available)

    def _open_selected(self) -> None:
        items = self._selected_items()
        if len(items) == 1 and items[0].data(0, AVAILABLE_ROLE):
            QDesktopServices.openUrl(QUrl.fromLocalFile(items[0].text(0)))

    def _remove_selected(self) -> None:
        items = self._selected_items()
        if not items or self._scanning:
            return
        names = "\n".join(it.text(0) for it in items)
        tracks = sum(int(it.text(1)) for it in items)
        answer = QMessageBox.question(
            self, "Kivétel a tárból",
            f"Kiveszed a tárból ezeket a mappákat?\n\n{names}\n\n"
            f"{tracks} szám tűnik el a zenetárból. A fájlok a lemezen maradnak, "
            "a mappa később újra felvehető.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        for it in items:
            self.library.remove_folder(it.data(0, ID_ROLE))
        self.refresh()
        self.folder_removed.emit()
