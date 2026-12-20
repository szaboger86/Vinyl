"""Beszerzési lista nézet: felírható, milyen előadót / albumot szeretnénk beszerezni.

Felül a beviteli sor (Előadó, Album, Hozzáadás), alatta a „Beszerzendő” lista, legalul a
„Beszerezve” lista. A pipa a két lista között mozgatja a tételt, és rögzíti a dátumot.
Dupla kattintással (vagy F2-vel) az előadó és az album szövege javítható, Delete-tel törölhető.
"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library.wishlist import Wishlist

ID_ROLE = Qt.UserRole


def hu_date(iso: str) -> str:
    """2026-12-20 -> 2026.12.20."""
    return f"{iso.replace('-', '.')}." if iso else ""


def _separator() -> QFrame:
    line = QFrame()
    line.setObjectName("sep")
    line.setFixedHeight(1)
    return line


class WishlistPanel(QWidget):
    def __init__(self, wishlist: Wishlist, parent=None) -> None:
        super().__init__(parent)
        self.wishlist = wishlist
        self._filling = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(24, 14, 24, 10)
        head.setSpacing(12)
        title = QLabel("Beszerzési lista")
        title.setObjectName("title")
        self.summary = QLabel()
        self.summary.setObjectName("dim")
        head.addWidget(title)
        head.addWidget(self.summary, 0, Qt.AlignBottom)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addWidget(_separator())

        body = QVBoxLayout()
        body.setContentsMargins(24, 14, 24, 14)
        body.setSpacing(8)

        # beviteli sor
        row = QHBoxLayout()
        row.setSpacing(8)
        self.artist_edit = QLineEdit()
        self.artist_edit.setPlaceholderText("Előadó")
        self.album_edit = QLineEdit()
        self.album_edit.setPlaceholderText("Album (üresen hagyható: az előadó bármelyik albuma)")
        add_btn = QPushButton("Hozzáadás")
        add_btn.clicked.connect(self._add)
        for edit in (self.artist_edit, self.album_edit):
            edit.returnPressed.connect(self._add)
        row.addWidget(self.artist_edit, 2)
        row.addWidget(self.album_edit, 3)
        row.addWidget(add_btn)
        body.addLayout(row)

        self.pending_title = QLabel()
        self.pending_title.setObjectName("sectionTitle")
        body.addSpacing(6)
        body.addWidget(self.pending_title)
        self.pending_tree = self._make_tree(("Előadó", "Album", "Felvéve"))
        body.addWidget(self.pending_tree, 3)

        self.done_title = QLabel()
        self.done_title.setObjectName("sectionTitle")
        body.addSpacing(6)
        body.addWidget(self.done_title)
        self.done_tree = self._make_tree(("Előadó", "Album", "Felvéve", "Beszerezve"))
        body.addWidget(self.done_tree, 2)

        lay.addLayout(body, 1)
        self.refresh()

    def _make_tree(self, headers: tuple[str, ...]) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setObjectName("wishlist")
        tree.setColumnCount(len(headers))
        tree.setHeaderLabels(headers)
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        # csak az előadó és az album javítható, a dátumok nem
        tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tree.itemDoubleClicked.connect(lambda item, col, t=tree: self._edit(t, item, col))
        header = tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for col in range(2, len(headers)):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        tree.itemChanged.connect(self._item_changed)
        tree.setContextMenuPolicy(Qt.CustomContextMenu)
        tree.customContextMenuRequested.connect(lambda pos, t=tree: self._context_menu(t, pos))
        QShortcut(QKeySequence.Delete, tree, activated=lambda t=tree: self._delete(t),
                  context=Qt.WidgetShortcut)
        QShortcut(QKeySequence("F2"), tree, context=Qt.WidgetShortcut,
                  activated=lambda t=tree: self._edit(t, t.currentItem(), t.currentColumn()))
        return tree

    def focus_input(self) -> None:
        self.artist_edit.setFocus()
        self.artist_edit.selectAll()

    # ---------- megjelenítés ----------
    def refresh(self) -> None:
        self._filling = True
        try:
            pending = self.wishlist.pending()
            completed = self.wishlist.completed()
            self._fill(self.pending_tree, pending, done=False)
            self._fill(self.done_tree, completed, done=True)
            self.pending_title.setText(f"BESZERZENDŐ ({len(pending)})")
            self.done_title.setText(f"BESZEREZVE ({len(completed)})")
            self.summary.setText(f"{len(pending)} beszerzendő · {len(completed)} beszerezve")
        finally:
            self._filling = False

    @staticmethod
    def _fill(tree: QTreeWidget, items: list[dict], done: bool) -> None:
        tree.clear()
        for it in items:
            cols = [it["artist"], it["album"], hu_date(it["added"])]
            if done:
                cols.append(hu_date(it["done"]))
            row = QTreeWidgetItem(cols)
            row.setData(0, ID_ROLE, it["id"])
            row.setFlags(row.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
            row.setCheckState(0, Qt.Checked if done else Qt.Unchecked)
            row.setToolTip(2, "Felvéve a listára")
            if done:
                row.setToolTip(3, "Kipipálva (beszerezve)")
            tree.addTopLevelItem(row)

    # ---------- műveletek ----------
    def _add(self) -> None:
        artist = self.artist_edit.text().strip()
        album = self.album_edit.text().strip()
        if not artist and not album:
            self.artist_edit.setFocus()
            return
        self.wishlist.add(artist, album)
        self.artist_edit.clear()
        self.album_edit.clear()
        self.artist_edit.setFocus()
        self.refresh()

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._filling:
            return
        item_id = item.data(0, ID_ROLE)
        entry = self.wishlist.get(item_id)
        if entry is None:
            return
        checked = item.checkState(0) == Qt.Checked
        if column == 0 and checked != bool(entry["done"]):
            # a pipa átrakja a másik listába; a sor frissítése a jelzés után történjen
            self.wishlist.set_done(item_id, checked)
            self._defer_refresh()
            return
        if column in (0, 1):
            self.wishlist.update(item_id, artist=item.text(0).strip(), album=item.text(1).strip())

    def _defer_refresh(self) -> None:
        QTimer.singleShot(0, self.refresh)

    @staticmethod
    def _edit(tree: QTreeWidget, item: QTreeWidgetItem | None, column: int) -> None:
        if item is not None:
            tree.editItem(item, column if column in (0, 1) else 0)

    def _selected_ids(self, tree: QTreeWidget) -> list[int]:
        return [it.data(0, ID_ROLE) for it in tree.selectedItems()]

    def _delete(self, tree: QTreeWidget) -> None:
        ids = self._selected_ids(tree)
        if not ids:
            return
        text = "a kijelölt tételt" if len(ids) == 1 else f"a kijelölt {len(ids)} tételt"
        answer = QMessageBox.question(self, "Törlés", f"Biztosan törlöd {text} a listáról?")
        if answer != QMessageBox.Yes:
            return
        self.wishlist.remove(ids)
        self.refresh()

    def _context_menu(self, tree: QTreeWidget, pos) -> None:
        item = tree.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            tree.setCurrentItem(item)
        menu = QMenu(self)
        done = tree is self.done_tree
        toggle = menu.addAction("Vissza a beszerzendők közé" if done else "Beszerezve (kipipálás)")
        edit = menu.addAction("Szerkesztés")
        menu.addSeparator()
        delete = menu.addAction("Törlés")
        chosen = menu.exec(tree.viewport().mapToGlobal(pos))
        if chosen is toggle:
            for item_id in self._selected_ids(tree):
                self.wishlist.set_done(item_id, not done)
            self.refresh()
        elif chosen is edit:
            self._edit(tree, item, tree.currentColumn())
        elif chosen is delete:
            self._delete(tree)
