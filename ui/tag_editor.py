"""Tagszerkesztő: zenefájlok címkéinek írása (egyelőre csak MP3, ID3v2.3).

Két helyen jelenik meg ugyanaz a szerkesztő (TagEditor):
- a középső számlista jobb gombos menüjéből a jobb panelen, a Lejátszási lista helyén;
- Eszközök → Tag szerkesztő…: külön ablak (TagEditorDialog), bal oldalt a zenetár MP3-as
  számai fában (Előadó → Album → Szám), jobb oldalt a szerkesztő.

A szerkesztő kétoszlopos táblázat (Mező | Érték). Egy számnál minden mező egy táblázatban van.
Több számnál felül a közös mezők (ezek mindegyik számra íródnak; ahol eltérnek, ott
„‹több érték›” áll, és csak akkor íródik át, ha beleírsz), alatta lapozva számonként a Cím és a
Sorszám. Alul félkövérrel az épp látott szám útvonala. A program fájlt nem mozgat, nem nevez át.
"""

import re
from collections import defaultdict

from PySide6.QtCore import QPersistentModelIndex, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library.db import Library, fold
from library.tags import LABELS, PER_TRACK_FIELDS, TAG_FIELDS, read_tags, write_tags
from ui import style
from ui.icons import app_icon

KEY_ROLE = Qt.UserRole  # a mező kulcsa (title, artist, …)
MIXED_ROLE = Qt.UserRole + 1  # több számnál eltérő értékű, még nem írták át
ORIG_ROLE = Qt.UserRole + 2  # a betöltött érték (None, ha eltérő) – a törlés visszavonásához
DELETE_ROLE = Qt.UserRole + 3  # törlésre jelölve (jobb klikk / Delete)
MIXED_TEXT = "‹több érték›"
DELETE_TEXT = "‹törlődik›"
DELETE_COLOR = "#e5484d"  # mindkét témán jól látszó piros
PATHS_ROLE = Qt.UserRole  # a fában: az elem alatti számok útvonalai

# egyszerű ellenőrzés mentés előtt
_CHECKS = {
    "date": (re.compile(r"^\d{4}(-\d\d(-\d\d)?)?$"), "az Év alakja ÉÉÉÉ (vagy ÉÉÉÉ-HH-NN)"),
    "tracknumber": (re.compile(r"^\d+(/\d+)?$"), "a Sorszám szám (vagy szám/összes, pl. 3/12)"),
    "discnumber": (re.compile(r"^\d+(/\d+)?$"), "a Lemez szám (vagy szám/összes, pl. 1/2)"),
}


class _ValueDelegate(QStyledItemDelegate):
    """Csak az Érték oszlop írható. Az üresen hagyott mező soha nem töröl (= nincs változás):
    törölni csak szándékosan lehet, jobb klikkel vagy a Delete billentyűvel."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._editing: QPersistentModelIndex | None = None

    def initStyleOption(self, option, index) -> None:  # noqa: N802
        """A szerkesztett cella saját szövegét nem rajzoljuk ki: különben a szerkesztő alól
        kilátszik a régi érték, és úgy tűnik, mintha rá írnál."""
        super().initStyleOption(option, index)
        if self._editing is not None and self._editing == QPersistentModelIndex(index):
            option.text = ""

    def destroyEditor(self, editor, index) -> None:  # noqa: N802
        self._editing = None
        super().destroyEditor(editor, index)

    def sizeHint(self, option, index):  # noqa: N802
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height() + 2, option.fontMetrics.height() + 14))
        return size

    def createEditor(self, parent, option, index):  # noqa: N802
        if index.column() != 1:
            return None
        editor = QLineEdit(parent)
        editor.setAutoFillBackground(True)  # átlátszatlan: a cella tartalma ne látsszon át
        self._editing = QPersistentModelIndex(index)
        editor.setObjectName("cellEditor")  # kis belső margó (ui.style), különben levágná a szöveget
        if index.data(DELETE_ROLE):
            editor.setPlaceholderText(DELETE_TEXT)
        elif index.data(MIXED_ROLE):
            editor.setPlaceholderText(MIXED_TEXT)
        return editor

    def setEditorData(self, editor, index) -> None:  # noqa: N802
        special = index.data(MIXED_ROLE) or index.data(DELETE_ROLE)
        editor.setText("" if special else index.data(Qt.DisplayRole) or "")

    def setModelData(self, editor, model, index) -> None:  # noqa: N802
        text = editor.text().strip()
        if not text:
            return  # az üresen hagyott (vagy kitörölt szövegű) mező = nincs változás
        model.setData(index, False, MIXED_ROLE)
        model.setData(index, False, DELETE_ROLE)
        model.setData(index, text, Qt.DisplayRole)


def _soft_highlight(view) -> None:
    """A paletta kiemelőszíne (amit a stíluslap nem fed, pl. a fa ágsávja) legyen halvány."""
    pal = view.palette()
    color = QColor(style.ACCENT)
    color.setAlphaF(0.16)
    pal.setColor(QPalette.Highlight, color)
    pal.setColor(QPalette.HighlightedText, QColor(style.TEXT0))
    view.setPalette(pal)


def _make_table() -> QTableWidget:
    table = QTableWidget(0, 2)
    table.setObjectName("tagTable")  # saját stílus: halvány kijelölés, sorelválasztó vonal
    table.setShowGrid(False)
    _soft_highlight(table)
    table.horizontalHeader().setVisible(False)  # a mezőnév magáért beszél
    table.verticalHeader().setVisible(False)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked
                          | QAbstractItemView.EditKeyPressed | QAbstractItemView.AnyKeyPressed)
    table.setItemDelegate(_ValueDelegate(table))
    table.setWordWrap(False)
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.Stretch)
    table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    # nincs saját görgetés: a táblázat akkora, mint a tartalma, az egész szerkesztő görgethető
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return table


def _fit_height(table: QTableWidget) -> None:
    table.resizeRowsToContents()
    rows = sum(table.rowHeight(r) for r in range(table.rowCount()))
    table.setFixedHeight(rows + 2 * table.frameWidth())


class TagEditor(QWidget):
    saved = Signal(list)  # a módosított fájlok útvonalai
    close_requested = Signal()

    def __init__(self, panel_mode: bool = False, parent=None) -> None:
        """panel_mode: a jobb panelen (fejléc ✕ gombbal); különben az ablak része."""
        super().__init__(parent)
        self.paths: list[str] = []
        self.orig: dict[str, dict[str, str]] = {}
        self.common_keys: list[str] = []
        self.track_edits: dict[str, dict[str, str]] = defaultdict(dict)
        self.page = 0
        self._filling = False
        self._skipped = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        if panel_mode:
            head = QWidget()
            head.setFixedHeight(32)
            hrow = QHBoxLayout(head)
            hrow.setContentsMargins(10, 0, 4, 0)
            title = QLabel("CÍMKÉK SZERKESZTÉSE")
            title.setObjectName("sectionTitle")
            close = QPushButton("✕")
            close.setObjectName("flat")
            close.setToolTip("Vissza a Lejátszási listához")
            close.clicked.connect(self._cancel)
            hrow.addWidget(title)
            hrow.addStretch(1)
            hrow.addWidget(close)
            lay.addWidget(head)

        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(10, 8, 10, 10)
        body.setSpacing(6)
        self.count_lbl = QLabel()
        self.count_lbl.setObjectName("dim")
        self.count_lbl.setWordWrap(True)
        body.addWidget(self.count_lbl)

        self.common = _make_table()
        self.common.itemChanged.connect(self._common_changed)
        self._wire_delete(self.common)
        body.addWidget(self.common)

        # lapozós rész: számonként a Cím és a Sorszám (csak több számnál)
        self.track_box = QWidget()
        tlay = QVBoxLayout(self.track_box)
        tlay.setContentsMargins(0, 6, 0, 0)
        tlay.setSpacing(4)
        pager = QHBoxLayout()
        self.prev_btn = QPushButton("◀ Előző")
        self.prev_btn.clicked.connect(lambda: self._go(self.page - 1))
        self.next_btn = QPushButton("Következő ▶")
        self.next_btn.clicked.connect(lambda: self._go(self.page + 1))
        self.page_lbl = QLabel()
        self.page_lbl.setAlignment(Qt.AlignCenter)
        pager.addWidget(self.prev_btn)
        pager.addWidget(self.page_lbl, 1)
        pager.addWidget(self.next_btn)
        tlay.addLayout(pager)
        self.per_track = _make_table()
        self.per_track.itemChanged.connect(self._track_changed)
        self._wire_delete(self.per_track)
        tlay.addWidget(self.per_track)
        body.addWidget(self.track_box)

        self.path_lbl = QLabel()
        self.path_lbl.setWordWrap(True)
        self.path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        font = self.path_lbl.font()
        font.setBold(True)
        self.path_lbl.setFont(font)
        body.addWidget(self.path_lbl)

        self.status = QLabel()
        self.status.setObjectName("dim")
        self.status.setWordWrap(True)
        body.addWidget(self.status)
        body.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(content)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(scroll, 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(10, 6, 10, 10)
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("Mégse" if panel_mode else "Elvetés")
        self.cancel_btn.clicked.connect(self._cancel)
        self.save_btn = QPushButton("Mentés")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.save)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.save_btn)
        lay.addLayout(buttons)

        self._panel_mode = panel_mode
        QShortcut(QKeySequence.Save, self, self.save, context=Qt.WidgetWithChildrenShortcut)
        self.load([])

    # ---------- betöltés ----------
    def load(self, paths: list[str], skipped: int = 0) -> None:
        """Új számok betöltése (a korábbi, nem mentett módosítások elvesznek)."""
        self.paths = list(paths)
        self._skipped = skipped
        self.orig = {p: read_tags(p) for p in self.paths}
        self.track_edits = defaultdict(dict)
        self.page = 0
        multi = len(self.paths) > 1
        self.common_keys = [k for k, _l in TAG_FIELDS if not (multi and k in PER_TRACK_FIELDS)]
        self._fill_common()
        self.track_box.setVisible(multi)
        self._show_page()
        n = len(self.paths)
        if not n:
            text = "Válassz ki egy vagy több MP3-as számot."
        elif multi:
            text = (f"{n} szám: a felső mezők mindegyikre íródnak; a Cím és a Sorszám "
                    "lent, számonként lapozva állítható. Üresen hagyott mező nem változik; "
                    "törlés: jobb klikk vagy Delete.")
        else:
            text = ("Dupla kattintással vagy gépeléssel írható az érték. Üresen hagyott mező "
                    "nem változik; törlés: jobb klikk vagy Delete.")
        if skipped:
            text += f" {skipped} nem MP3 szám kimaradt (egyelőre csak MP3 szerkeszthető)."
        self.count_lbl.setText(text)
        self.status.clear()
        self.setEnabled(True)
        self._update_buttons()

    def _set_row(self, table: QTableWidget, row: int, key: str, value: str | None,
                 orig: str | None = "", deleted: bool = False) -> None:
        """value: a mutatott érték (None = eltérő); orig: a betöltött érték (None = eltérő)."""
        name = QTableWidgetItem(LABELS[key])
        name.setFlags(Qt.ItemIsEnabled)
        name.setForeground(QColor(style.TEXT2))
        val = QTableWidgetItem("" if value is None else value)
        val.setData(KEY_ROLE, key)
        val.setData(MIXED_ROLE, value is None)
        val.setData(ORIG_ROLE, orig)
        val.setData(DELETE_ROLE, deleted)
        table.setItem(row, 0, name)
        table.setItem(row, 1, val)
        self._style_value(val)

    @staticmethod
    def _style_value(item: QTableWidgetItem) -> None:
        mixed = bool(item.data(MIXED_ROLE))
        deleted = bool(item.data(DELETE_ROLE))
        font = QFont(item.font())
        font.setItalic(mixed or deleted)
        item.setFont(font)
        if deleted:
            item.setText(DELETE_TEXT)
            item.setForeground(QColor(DELETE_COLOR))
        elif mixed:
            item.setText(MIXED_TEXT)
            item.setForeground(QColor(style.TEXT2))
        else:
            item.setForeground(QColor(style.TEXT0))

    def _fill_common(self) -> None:
        self._filling = True
        self.common.setRowCount(len(self.common_keys))
        for row, key in enumerate(self.common_keys):
            values = {self.orig[p].get(key, "") for p in self.paths}
            value = values.pop() if len(values) == 1 else None
            self._set_row(self.common, row, key, value, orig=value)
        self._filling = False
        _fit_height(self.common)

    def _show_page(self) -> None:
        """A lapozós rész (több számnál) és az útvonal az aktuális számhoz."""
        if not self.paths:
            self.path_lbl.clear()
            self.per_track.setRowCount(0)
            return
        path = self.paths[self.page]
        self.path_lbl.setText(path)
        if len(self.paths) > 1:
            self._filling = True
            self.per_track.setRowCount(len(PER_TRACK_FIELDS))
            for row, key in enumerate(PER_TRACK_FIELDS):
                orig = self.orig[path].get(key, "")
                edits = self.track_edits[path]
                deleted = key in edits and edits[key] is None
                value = orig if deleted or key not in edits else edits[key]
                self._set_row(self.per_track, row, key, value, orig=orig, deleted=deleted)
            self._filling = False
            _fit_height(self.per_track)
            self.page_lbl.setText(f"Szám {self.page + 1} / {len(self.paths)}")
            self.prev_btn.setEnabled(self.page > 0)
            self.next_btn.setEnabled(self.page < len(self.paths) - 1)

    def _go(self, page: int) -> None:
        if 0 <= page < len(self.paths):
            self.per_track.setCurrentItem(None)  # a nyitott szerkesztő értéke még bekerül
            self.page = page
            self._show_page()

    # ---------- módosítások ----------
    def _common_changed(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != 1:
            return
        self._filling = True
        self._style_value(item)
        self._filling = False
        self._update_buttons()

    def _track_changed(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != 1:
            return
        self._filling = True
        self._style_value(item)
        self._filling = False
        edits = self.track_edits[self.paths[self.page]]
        key = item.data(KEY_ROLE)
        if item.data(DELETE_ROLE):
            edits[key] = None  # törlésre jelölve
        elif item.text().strip() != (item.data(ORIG_ROLE) or "") or key in edits:
            edits[key] = item.text().strip()
        self._update_buttons()

    # ---------- törlés: csak szándékosan (jobb klikk / Delete) ----------
    def _wire_delete(self, table: QTableWidget) -> None:
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(lambda pos, t=table: self._delete_menu(t, pos))
        QShortcut(QKeySequence.Delete, table, lambda t=table: self._toggle_delete(t),
                  context=Qt.WidgetShortcut)

    def _value_item(self, table: QTableWidget, row: int | None = None) -> QTableWidgetItem | None:
        row = table.currentRow() if row is None else row
        return table.item(row, 1) if row >= 0 else None

    def _has_value(self, table: QTableWidget, item: QTableWidgetItem) -> bool:
        """Van-e mit törölni: a fájl(ok) közül legalább egyben van ilyen címke."""
        key = item.data(KEY_ROLE)
        paths = self.paths if table is self.common else [self.paths[self.page]]
        return any(self.orig[p].get(key) for p in paths)

    def _delete_menu(self, table: QTableWidget, pos) -> None:
        index = table.indexAt(pos)
        if not index.isValid():
            return
        item = self._value_item(table, index.row())
        table.setCurrentCell(index.row(), 1)
        menu = QMenu(self)
        label = LABELS[item.data(KEY_ROLE)]
        if item.data(DELETE_ROLE):
            menu.addAction(f"„{label}” törlésének visszavonása").triggered.connect(
                lambda: self._set_deleted(table, item, False))
        else:
            many = table is self.common and len(self.paths) > 1
            act = menu.addAction(f"„{label}” törlése" + (" mindegyikből" if many else ""))
            act.setEnabled(self._has_value(table, item))
            act.triggered.connect(lambda: self._set_deleted(table, item, True))
        menu.exec(table.viewport().mapToGlobal(pos))

    def _toggle_delete(self, table: QTableWidget) -> None:
        item = self._value_item(table)
        if item is None:
            return
        if item.data(DELETE_ROLE):
            self._set_deleted(table, item, False)
        elif self._has_value(table, item):
            self._set_deleted(table, item, True)

    def _set_deleted(self, table: QTableWidget, item: QTableWidgetItem, deleted: bool) -> None:
        """Törlésre jelölés / visszavonás; visszavonáskor a betöltött érték jön vissza."""
        orig = item.data(ORIG_ROLE)
        self._filling = True
        item.setData(DELETE_ROLE, deleted)
        item.setData(MIXED_ROLE, not deleted and orig is None)
        item.setText(orig or "")
        self._filling = False
        if table is self.per_track:
            edits = self.track_edits[self.paths[self.page]]
            if deleted:
                edits[item.data(KEY_ROLE)] = None
            else:
                edits.pop(item.data(KEY_ROLE), None)
        self._filling = True
        self._style_value(item)
        self._filling = False
        self._update_buttons()

    def _changes(self) -> dict[str, dict[str, str]]:
        """Fájlonként a ténylegesen módosuló címkék (ami nem tér el az eredetitől, kimarad)."""
        common = {}
        for row in range(self.common.rowCount()):
            item = self.common.item(row, 1)
            if item.data(DELETE_ROLE):
                common[item.data(KEY_ROLE)] = ""  # "" = a címke törlése
            elif not item.data(MIXED_ROLE) and item.text().strip():
                common[item.data(KEY_ROLE)] = item.text().strip()
        if len(self.paths) == 1:
            per_file = {self.paths[0]: common}
        else:
            per_file = {}
            for p in self.paths:
                # számonként: None = törlésre jelölve ("" a fájlba), üres szöveg = nincs változás
                own = {k: ("" if v is None else v) for k, v in self.track_edits.get(p, {}).items()
                       if v is None or v}
                per_file[p] = {**common, **own}
        out = {}
        for path, fields in per_file.items():
            diff = {k: v for k, v in fields.items() if v != self.orig[path].get(k, "")}
            if diff:
                out[path] = diff
        return out

    def is_dirty(self) -> bool:
        return bool(self._changes())

    def _update_buttons(self) -> None:
        dirty = bool(self.paths) and self.is_dirty()
        self.save_btn.setEnabled(dirty)
        self.cancel_btn.setEnabled(dirty or self._panel_mode)

    def _cancel(self) -> None:
        if self._panel_mode:
            self.close_requested.emit()
        else:
            self.load(self.paths, self._skipped)  # elveti a módosításokat

    def _check(self, changes: dict[str, dict[str, str]]) -> str | None:
        for fields in changes.values():
            for key, value in fields.items():
                rule = _CHECKS.get(key)
                if rule and value and not rule[0].match(value):
                    return f"Hibás érték: „{value}” – {rule[1]}."
        return None

    def _confirm(self, changes: dict[str, dict[str, str]]) -> bool:
        """Megerősítés: mi módosul, és külön kiemelve, mi törlődik (hány fájlból)."""
        order = list(LABELS).index
        changed, deleted = defaultdict(int), defaultdict(int)
        for fields in changes.values():
            for key, value in fields.items():
                (changed if value else deleted)[key] += 1
        lines = [f"{len(changes)} fájl címkéi módosulnak."]
        if changed:
            lines.append("Módosul: " + ", ".join(f"{LABELS[k]} ({n} fájl)"
                                                 for k, n in sorted(changed.items(), key=lambda x: order(x[0]))))
        if deleted:
            lines.append("⚠ Törlődik: " + ", ".join(f"{LABELS[k]} ({n} fájlból)"
                                                    for k, n in sorted(deleted.items(), key=lambda x: order(x[0]))))
        lines.append("A módosítás közvetlenül a zenefájlokba íródik.")
        box = QMessageBox(QMessageBox.Warning if deleted else QMessageBox.Question,
                          "Címkék mentése", "\n\n".join(lines),
                          QMessageBox.Save | QMessageBox.Cancel, self)
        box.setDefaultButton(QMessageBox.Cancel if deleted else QMessageBox.Save)
        return box.exec() == QMessageBox.Save

    def save(self) -> bool:
        """A módosítások beírása a fájlokba (megerősítés után). Igaz, ha sikerült (vagy nem volt mit)."""
        for table in (self.common, self.per_track):
            table.setCurrentItem(None)  # a nyitott szerkesztő értéke is bekerüljön
        changes = self._changes()
        if not changes:
            return True
        problem = self._check(changes)
        if problem:
            QMessageBox.warning(self, "Címkék mentése", problem)
            return False
        if not self._confirm(changes):
            return False
        written, errors = [], []
        for path, fields in changes.items():
            try:
                write_tags(path, fields)
                written.append(path)
            except Exception as exc:  # noqa: BLE001 – a többi fájlt attól még írjuk
                errors.append(f"{path}: {exc}")
        if errors:
            QMessageBox.warning(self, "Címkék mentése",
                                f"{len(errors)} fájlt nem sikerült írni:\n\n" + "\n".join(errors[:10]))
        page = self.page
        self.load(self.paths, self._skipped)
        self._go(min(page, len(self.paths) - 1))
        self.status.setText(f"Mentve: {len(written)} fájl." if written else "")
        if written:
            self.saved.emit(written)
        return not errors


class TagEditorDialog(QDialog):
    """Eszközök → Tag szerkesztő: bal oldalt a zenetár MP3-as számai, jobb oldalt a szerkesztő."""

    saved = Signal(list)

    def __init__(self, library: Library, settings, parent=None) -> None:
        super().__init__(parent)
        self.library = library
        self._settings = settings
        self._selected_paths: list[str] = []
        self._restoring = False
        self.setWindowTitle("Vinyl – Tag szerkesztő")
        self.setWindowIcon(app_icon())
        self.setModal(False)
        self.resize(1000, 640)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        left = QWidget()
        llay = QVBoxLayout(left)
        llay.setContentsMargins(0, 0, 0, 0)
        llay.setSpacing(6)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Szűrés — előadó, album, cím, fájlnév…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        llay.addWidget(self.filter_edit)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setProperty("card", True)  # keretes lista, látható kijelölés (ui.style)
        _soft_highlight(self.tree)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        llay.addWidget(self.tree, 1)
        self.tree_info = QLabel()
        self.tree_info.setObjectName("dim")
        self.tree_info.setWordWrap(True)
        llay.addWidget(self.tree_info)

        self.editor = TagEditor(panel_mode=False)
        self.editor.saved.connect(self._editor_saved)
        splitter.addWidget(left)
        splitter.addWidget(self.editor)
        splitter.setSizes([400, 600])
        lay.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close = QPushButton("Bezárás")
        close.clicked.connect(self.reject)
        bottom.addWidget(close)
        lay.addLayout(bottom)

        geometry = settings.value("tageditor/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self.refresh()

    # ---------- a fa ----------
    def refresh(self) -> None:
        """A fa újraépítése a zenetárból (Előadó → Album → Szám); a kijelölés megmarad."""
        keep = set(self._selected_paths)
        self._restoring = True
        self.tree.clear()
        artists: dict[str, QTreeWidgetItem] = {}
        albums: dict[tuple[str, str], QTreeWidgetItem] = {}
        rows = self.library.tracks_of_format("MP3")
        for artist, album, year, disc, no, title, path in rows:
            a = artists.get(artist)
            if a is None:
                a = artists[artist] = QTreeWidgetItem(self.tree, [artist])
            al = albums.get((artist, album))
            if al is None:
                al = albums[(artist, album)] = QTreeWidgetItem(a, [f"{album} ({year})" if year else album])
            label = f"{no:02d}. {title}" if no else title
            t = QTreeWidgetItem(al, [label])
            t.setData(0, PATHS_ROLE, [path])
            t.setToolTip(0, path)
            if path in keep:
                t.setSelected(True)
                al.setExpanded(True)
                a.setExpanded(True)
        for item in (*artists.values(), *albums.values()):
            item.setData(0, PATHS_ROLE, None)  # a gyerekekből számoljuk
        self._restoring = False
        self.tree_info.setText(f"{len(rows)} MP3 szám · {len(artists)} előadó. "
                               "Egy előadót vagy albumot kijelölve az összes száma szerkeszthető.")
        self._apply_filter()

    def _apply_filter(self) -> None:
        words = fold(self.filter_edit.text()).split()
        for i in range(self.tree.topLevelItemCount()):
            a = self.tree.topLevelItem(i)
            a_hit = all(w in fold(a.text(0)) for w in words)
            a_any = False
            for j in range(a.childCount()):
                al = a.child(j)
                al_hit = a_hit or all(w in fold(f"{a.text(0)} {al.text(0)}") for w in words)
                al_any = False
                for k in range(al.childCount()):
                    t = al.child(k)
                    hay = fold(f"{a.text(0)} {al.text(0)} {t.text(0)} {t.data(0, PATHS_ROLE)[0]}")
                    hit = al_hit or all(w in hay for w in words)
                    t.setHidden(not hit)
                    al_any |= hit
                al.setHidden(not al_any)
                if words and al_any and not al_hit:
                    al.setExpanded(True)
                a_any |= al_any
            a.setHidden(not a_any)
            if words and a_any and not a_hit:
                a.setExpanded(True)

    def _paths_of(self, item: QTreeWidgetItem) -> list[str]:
        own = item.data(0, PATHS_ROLE)
        if own:
            return list(own)
        out = []
        for i in range(item.childCount()):
            child = item.child(i)
            if not child.isHidden():
                out += self._paths_of(child)
        return out

    def _selection_changed(self) -> None:
        if self._restoring:
            return
        paths = list(dict.fromkeys(p for it in self.tree.selectedItems() for p in self._paths_of(it)))
        if paths == self._selected_paths:
            return
        if self.editor.is_dirty() and not self._ask_save():
            self._restore_selection()
            return
        self._selected_paths = paths
        self.editor.load(paths)

    def _ask_save(self) -> bool:
        """Nem mentett módosítás: Mentés / Elvetés / Mégse. Igaz, ha továbbléphetünk."""
        answer = QMessageBox.question(
            self, "Tag szerkesztő", "A módosítások még nincsenek mentve. Menti őket?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.editor.save()
        return answer == QMessageBox.Discard

    def _restore_selection(self) -> None:
        keep = set(self._selected_paths)
        self._restoring = True
        self.tree.clearSelection()
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            own = item.data(0, PATHS_ROLE)
            if own and own[0] in keep:
                item.setSelected(True)
            stack += [item.child(i) for i in range(item.childCount())]
        self._restoring = False

    def _editor_saved(self, paths: list[str]) -> None:
        self.saved.emit(paths)  # a főablak újraolvassa a tárba, és meghívja a refresh()-t

    # ---------- ablak ----------
    def reject(self) -> None:
        """Bezárás (✕, Esc, Bezárás gomb): mentetlen módosításnál előbb rákérdez."""
        if self.editor.is_dirty() and not self._ask_save():
            return
        self._settings.setValue("tageditor/geometry", self.saveGeometry())
        super().reject()
