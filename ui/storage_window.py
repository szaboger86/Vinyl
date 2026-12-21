"""Eszközök → Zenék tárolása: nyilvántartás arról, melyik előadó zenéi hol vannak.

Előadónként egy sor (Előadó · Album · Tárolás helye …). Az előadókat és albumokat a program
a zenetárból tölti ki; a többi oszlopot (library.storage.FIELDS) kézzel írod: dupla kattintás
vagy F2 a soron, vagy több kijelölt előadóra egyszerre a jobb gombos menüből, vagy – mint
az Excelben – a cella jobb alsó sarkában lévő kis négyzetet le- vagy felhúzva a többi sorba
másolható. A változások Ctrl+Z-vel visszavonhatók. A sor lenyitva az előadó albumait mutatja. Az ablak csak nyilvántartás: nem játszik le és nem mozgat fájlt.
"""

from collections import defaultdict

from PySide6.QtCore import QEvent, QItemSelectionModel, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QKeySequence, QPalette, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCompleter,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library.db import Library, fold
from library.storage import FIELDS, StorageRegistry
from ui import style
from ui.icons import app_icon
from ui.track_table import codec_color, split_mka_name


def album_tokens(formats: dict[str, str]) -> list[str]:
    """Egy album formátumcímkéi a {formátum: példa-fájl} párokból.

    MKA-nál a fájlnév végi hangsáv-leírásból („DTS 5.1 · FLAC 2.0”), különben a formátum neve."""
    tokens = []
    for fmt, path in sorted(formats.items()):
        tracks = ""
        if fmt in ("MKA", "MKV"):
            stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            tracks = split_mka_name(path, stem)[1]
        tokens += [t.strip() for t in tracks.split("·")] if tracks else [fmt or "?"]
    return list(dict.fromkeys(tokens))


def artist_tokens(per_album: list[list[str]]) -> list[str]:
    """Az előadó összesítője: albumonként a fő hang (MKA-nál az első hangsáv), ismétlés nélkül."""
    return list(dict.fromkeys(t[0] for t in per_album if t))

ARTIST_COL, ALBUM_COL, FORMAT_COL = 0, 1, 2
FIELD_COLS = {key: 3 + i for i, (key, _title) in enumerate(FIELDS)}
ARTIST_ROLE = Qt.UserRole  # az előadó neve (csak az előadósorokon)
SEARCH_ROLE = Qt.UserRole + 1  # amiben a szűrő keres (ékezet nélkül)
TOKENS_ROLE = Qt.UserRole + 2  # a Formátum oszlop címkéi (["MP3"], ["DTS 5.1", "FLAC 2.0"] …)
SEP = " · "
ROW_EXTRA = 8  # ennyi képponttal magasabbak a sorok az alapnál
HANDLE = 7  # a kitöltő négyzet mérete (px)
UNDO_LIMIT = 50  # ennyi lépés vonható vissza


class _Item(QTreeWidgetItem):
    """Kis- és nagybetűtől független rendezés; a „12 album” szám szerint rendeződik."""

    def __lt__(self, other) -> bool:  # noqa: D105
        col = self.treeWidget().sortColumn() if self.treeWidget() else 0
        a, b = self.text(col), other.text(col)
        if col == ALBUM_COL and self.childCount() > 1 and other.childCount() > 1:
            return self.childCount() < other.childCount()
        # az üres mező rendezéskor a végére kerül (így a hiányzók egy helyen látszanak)
        if not a or not b:
            return bool(a) and not b
        return fold(a) < fold(b)


class _FieldDelegate(QStyledItemDelegate):
    """Csak az előadósorok szerkeszthető oszlopai írhatók; gépeléskor felajánlja a korábbi értékeket."""

    def __init__(self, window: "StorageWindow") -> None:
        super().__init__(window)
        self._window = window

    def sizeHint(self, option, index):  # noqa: N802
        """Magasabb sorok: a szerkesztőmező (kerettel) is kényelmesen elférjen benne."""
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height() + ROW_EXTRA, option.fontMetrics.height() + 18))
        return size

    def _paint_tokens(self, painter, option, index, tokens: list[str]) -> None:
        """A Formátum oszlop: minden címke a saját neonszínével, halvány „·” elválasztóval."""
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        qstyle = widget.style() if widget else QApplication.style()
        qstyle.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)
        rect = qstyle.subElementRect(QStyle.SE_ItemViewItemText, opt, widget).adjusted(2, 0, -2, 0)
        fm = opt.fontMetrics
        painter.save()
        painter.setClipRect(rect)
        painter.setFont(opt.font)
        x = rect.left()
        dim_child = index.parent().isValid()
        for i, token in enumerate(tokens):
            if i:
                painter.setPen(QColor(style.TEXT2))
                painter.drawText(QRect(x, rect.top(), rect.right() - x, rect.height()),
                                 Qt.AlignLeft | Qt.AlignVCenter, SEP)
                x += fm.horizontalAdvance(SEP)
            color = codec_color(token)
            if dim_child:  # az albumsorok halkabbak az előadó soránál
                color.setAlphaF(0.75)
            painter.setPen(color)
            painter.drawText(QRect(x, rect.top(), rect.right() - x, rect.height()),
                             Qt.AlignLeft | Qt.AlignVCenter, token)
            x += fm.horizontalAdvance(token)
        painter.restore()

    def paint(self, painter, option, index) -> None:
        tokens = index.data(TOKENS_ROLE) if index.column() == FORMAT_COL else None
        fg = index.data(Qt.ForegroundRole)
        if tokens:
            self._paint_tokens(painter, option, index, tokens)
        elif fg is None:
            super().paint(painter, option, index)
        else:
            # a stíluslap ::item színe felülírná a cella saját színét: a szöveget mi írjuk ki
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            text, opt.text = opt.text, ""
            widget = opt.widget
            qstyle = widget.style() if widget else QApplication.style()
            qstyle.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)
            rect = qstyle.subElementRect(QStyle.SE_ItemViewItemText, opt, widget)
            painter.save()
            painter.setFont(opt.font)
            painter.setPen(fg.color())
            elided = opt.fontMetrics.elidedText(text, Qt.ElideRight, rect.width() - 4)
            painter.drawText(rect.adjusted(2, 0, -2, 0), Qt.AlignLeft | Qt.AlignVCenter, elided)
            painter.restore()
        w = self._window
        if w.field_for_column(index.column()) is None or index.parent().isValid():
            return
        accent = QColor(style.ACCENT)
        if w.in_fill_range(index):  # húzás közben: ide fog másolódni
            painter.save()
            tint = QColor(accent)
            tint.setAlpha(50)
            painter.fillRect(option.rect, tint)
            painter.setPen(QPen(accent, 1, Qt.DashLine))
            painter.drawRect(option.rect.adjusted(0, 0, -1, -1))
            painter.restore()
        rect = w.handle_rect()
        if rect is not None and option.rect.contains(rect.center()):
            # az aktuális cella keretet kap, a négyzet ennek a sarkán ül (mint az Excelben)
            painter.save()
            painter.setPen(QPen(accent, 1))
            painter.drawRect(option.rect.adjusted(0, 0, -1, -1))
            painter.fillRect(rect.adjusted(-1, -1, 1, 1), QColor(style.BG1))
            painter.fillRect(rect, accent)
            painter.restore()

    def createEditor(self, parent, option, index):  # noqa: N802
        key = self._window.field_for_column(index.column())
        if key is None or index.parent().isValid():
            return None
        editor = QLineEdit(parent)
        # a globális QLineEdit-stílus belső margója a cellában levágná a szöveget
        editor.setStyleSheet("QLineEdit { padding: 0px 6px; }")
        completer = QCompleter(self._window.registry.values(key), editor)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        editor.setCompleter(completer)
        return editor


class StorageWindow(QWidget):
    def __init__(self, library: Library, registry: StorageRegistry, settings, parent=None) -> None:
        super().__init__(parent, Qt.Window)
        self.library = library
        self.registry = registry
        self._settings = settings
        self._filling = False
        self._undo: list[list[tuple[str, str, str]]] = []  # lépésenként: (előadó, mező, régi érték)
        self._fill_src: QTreeWidgetItem | None = None  # kitöltés-húzás: a forrássor …
        self._fill_end: QTreeWidgetItem | None = None  # … és ameddig húzzuk
        self._fill_col = 0
        self.setWindowTitle("Vinyl – Zenék tárolása")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(560, 320)
        self.resize(820, 560)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(12)
        title = QLabel("Zenék tárolása")
        title.setObjectName("title")
        self.summary = QLabel()
        self.summary.setObjectName("dim")
        head.addWidget(title)
        head.addWidget(self.summary)
        head.addStretch(1)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Szűrés — előadó, album, hely…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMinimumWidth(260)
        self.filter_edit.setMaximumWidth(320)
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        head.addWidget(self.filter_edit)
        lay.addLayout(head)

        self.tree = QTreeWidget()
        self.tree.setObjectName("storage")  # saját stílus: látható kijelölés, fejléc (ui.style)
        self.tree.setHeaderLabels(["Előadó", "Album", "Formátum", *(t for _k, t in FIELDS)])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)  # a szerkesztést mi indítjuk
        self.tree.setItemDelegate(_FieldDelegate(self))
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(ARTIST_COL, Qt.AscendingOrder)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(self._edit_item)
        self.tree.itemChanged.connect(self._item_changed)
        header = self.tree.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.resizeSection(ARTIST_COL, 240)
        header.resizeSection(ALBUM_COL, 220)
        header.resizeSection(FORMAT_COL, 150)
        lay.addWidget(self.tree, 1)
        QShortcut(QKeySequence(Qt.Key_F2), self.tree, self._edit_current,
                  context=Qt.WidgetShortcut)
        QShortcut(QKeySequence.Undo, self, self.undo)
        self.tree.viewport().setMouseTracking(True)
        self.tree.viewport().installEventFilter(self)
        self.tree.currentItemChanged.connect(lambda *_a: self.tree.viewport().update())
        self._scroll_timer = QTimer(self)  # húzás közben a lista széle felé görget
        self._scroll_timer.setInterval(40)
        self._scroll_timer.timeout.connect(self._fill_autoscroll)

        hint = QLabel("A tárolás helye dupla kattintással vagy F2-vel írható. A cella sarkában "
                      "lévő négyzetet le- vagy felhúzva a többi sorba másolható, több kijelölt "
                      "előadónak a jobb gombos menüből is megadható. Visszavonás: Ctrl+Z. "
                      "A program semmit nem mozgat.")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        geometry = settings.value("storage/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        state = settings.value("storage/header2")
        if state:
            header.restoreState(state)

    def field_for_column(self, column: int) -> str | None:
        return next((k for k, c in FIELD_COLS.items() if c == column), None)

    # ---------- feltöltés ----------
    def refresh(self) -> None:
        """A lista újraépítése a zenetárból; a kijelölés, a lenyitás és a görgetés megmarad."""
        selected = {it.data(ARTIST_COL, ARTIST_ROLE) for it in self.tree.selectedItems()}
        current = self.tree.currentItem()
        current_artist = current.data(ARTIST_COL, ARTIST_ROLE) if current else None
        expanded = {self.tree.topLevelItem(i).data(ARTIST_COL, ARTIST_ROLE)
                    for i in range(self.tree.topLevelItemCount())
                    if self.tree.topLevelItem(i).isExpanded()}
        scroll = self.tree.verticalScrollBar().value()

        albums = defaultdict(list)  # előadó -> [(album, év), …]
        for album, artist, year, *_rest in self.library.all_albums():
            albums[artist].append((album, year))
        formats = defaultdict(dict)  # (előadó, album) -> {formátum: példa-fájl}
        for artist, album, fmt, path in self.library.album_formats():
            formats[(artist, album)][fmt] = path

        # a lenyitónyíl sávját a paletta kiemelőszíne festi: legyen olyan halvány, mint a sor
        pal = self.tree.palette()
        highlight = QColor(style.ACCENT)
        highlight.setAlphaF(0.16)
        pal.setColor(QPalette.Highlight, highlight)
        self.tree.setPalette(pal)

        self._filling = True
        self.tree.setUpdatesEnabled(False)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for artist, items in albums.items():
            items.sort(key=lambda a: (a[1] or 9999, fold(a[0])))
            label = items[0][0] if len(items) == 1 else f"{len(items)} album"
            values = [self.registry.get(artist, key) for key, _t in FIELDS]
            per_album = [album_tokens(formats[(artist, a)]) for a, _y in items]
            tokens = per_album[0] if len(items) == 1 else artist_tokens(per_album)
            row = _Item([artist, label, SEP.join(tokens), *values])
            row.setData(FORMAT_COL, TOKENS_ROLE, tokens)
            row.setData(ARTIST_COL, ARTIST_ROLE, artist)
            row.setForeground(ARTIST_COL, QColor(style.TEXT0))
            if len(items) > 1:  # „3 album”: összesítés, nem albumcím
                row.setForeground(ALBUM_COL, QColor(style.TEXT2))
            row.setFlags(row.flags() | Qt.ItemIsEditable)
            row.setData(ARTIST_COL, SEARCH_ROLE,
                        fold(" ".join([artist, *(a for a, _y in items), *values,
                                       *(t for ts in per_album for t in ts)])))
            if len(items) > 1:
                for (album, year), album_toks in zip(items, per_album):
                    child = _Item(["", f"{album} ({year})" if year else album, SEP.join(album_toks)])
                    child.setData(FORMAT_COL, TOKENS_ROLE, album_toks)
                    child.setFlags(child.flags() & ~Qt.ItemIsSelectable)
                    child.setForeground(ALBUM_COL, QColor(style.TEXT2))
                    row.addChild(child)
            self.tree.addTopLevelItem(row)
            row.setExpanded(artist in expanded)
            row.setSelected(artist in selected)
            if artist == current_artist:
                self.tree.setCurrentItem(row, 0, QItemSelectionModel.NoUpdate)
        self.tree.setSortingEnabled(True)
        self.tree.setUpdatesEnabled(True)
        self._filling = False
        self._apply_filter()
        QTimer.singleShot(0, lambda: self.tree.verticalScrollBar().setValue(scroll))

    def _apply_filter(self) -> None:
        words = fold(self.filter_edit.text()).split()
        shown = missing = 0
        loc_col = FIELD_COLS["location"]
        for i in range(self.tree.topLevelItemCount()):
            row = self.tree.topLevelItem(i)
            hay = row.data(ARTIST_COL, SEARCH_ROLE) or ""
            visible = all(w in hay for w in words)
            row.setHidden(not visible)
            if visible:
                shown += 1
                missing += not row.text(loc_col)
        total = self.tree.topLevelItemCount()
        text = f"{shown} előadó" + (f" (összesen {total})" if shown != total else "")
        if missing:
            text += f"  ·  {missing} hely nélkül"
        self.summary.setText(text)

    # ---------- szerkesztés ----------
    def _edit_item(self, item: QTreeWidgetItem, column: int) -> None:
        if item.parent() is not None:  # albumsor: az előadóját szerkesztjük
            item = item.parent()
            column = ARTIST_COL
        col = column if self.field_for_column(column) else FIELD_COLS["location"]
        self.tree.setCurrentItem(item, col)
        self.tree.editItem(item, col)

    def _edit_current(self) -> None:
        item = self.tree.currentItem()
        if item is not None:
            self._edit_item(item, self.tree.currentColumn())

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        key = self.field_for_column(column)
        if self._filling or key is None or item.parent() is not None:
            return
        artist = item.data(ARTIST_COL, ARTIST_ROLE)
        value = item.text(column).strip()
        if value != self.registry.get(artist, key):
            self._store([artist], key, value)
        self._update_search(item)
        self._apply_filter()

    def _update_search(self, row: QTreeWidgetItem) -> None:
        albums = [row.child(i).text(ALBUM_COL) for i in range(row.childCount())] or [row.text(ALBUM_COL)]
        values = [row.text(c) for c in FIELD_COLS.values()]
        values += [row.text(FORMAT_COL)] + [row.child(i).text(FORMAT_COL) for i in range(row.childCount())]
        self._filling = True
        row.setData(ARTIST_COL, SEARCH_ROLE, fold(" ".join([row.text(ARTIST_COL), *albums, *values])))
        self._filling = False

    def _selected_rows(self) -> list[QTreeWidgetItem]:
        return [it for it in self.tree.selectedItems() if it.parent() is None]

    def _set_for_selected(self, key: str, value: str) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        self._store([r.data(ARTIST_COL, ARTIST_ROLE) for r in rows], key, value)
        self._show_values(rows, key, [value.strip()] * len(rows))

    def _show_values(self, rows: list[QTreeWidgetItem], key: str, values: list[str]) -> None:
        """A már elmentett értékek kiírása a sorokba (a mentést nem indítja újra)."""
        self._filling = True
        for r, v in zip(rows, values):
            r.setText(FIELD_COLS[key], v)
        self._filling = False
        for r in rows:
            self._update_search(r)
        self._apply_filter()
        self.tree.viewport().update()

    def _store(self, artists: list[str], key: str, value: str) -> None:
        """Mentés úgy, hogy Ctrl+Z-vel visszavonható legyen."""
        step = [(a, key, self.registry.get(a, key)) for a in artists
                if self.registry.get(a, key) != value.strip()]
        if not step:
            return
        self._undo.append(step)
        del self._undo[:-UNDO_LIMIT]
        self.registry.set([a for a, _k, _v in step], key, value)

    def undo(self) -> None:
        """Az utolsó módosítás visszavonása (szerkesztés, másolás vagy húzásos kitöltés)."""
        if not self._undo:
            return
        step = self._undo.pop()
        rows_by_artist = {self.tree.topLevelItem(i).data(ARTIST_COL, ARTIST_ROLE): self.tree.topLevelItem(i)
                          for i in range(self.tree.topLevelItemCount())}
        for artist, key, old in step:
            self.registry.set([artist], key, old)
            row = rows_by_artist.get(artist)
            if row is not None:
                self._show_values([row], key, [old])

    # ---------- kitöltés húzással (mint az Excelben) ----------
    def _handle_index(self):
        """Annak a cellának az indexe, amelyiken a kitöltő négyzet van (az aktuális sor mezője)."""
        item = self.tree.currentItem()
        if item is None or item.parent() is not None or item.isHidden():
            return None
        col = self.tree.currentColumn()
        if self.field_for_column(col) is None:
            col = FIELD_COLS[FIELDS[0][0]]
        return self.tree.indexFromItem(item, col)

    def handle_rect(self) -> QRect | None:
        """A kitöltő négyzet helye a lista nézetében (viewport-koordinátákban)."""
        if self.tree.state() == QAbstractItemView.EditingState and self._fill_src is None:
            return None
        index = self._handle_index()
        if index is None:
            return None
        cell = self.tree.visualRect(index)
        if not cell.isValid():
            return None
        return QRect(cell.right() - HANDLE + 1, cell.bottom() - HANDLE + 1, HANDLE, HANDLE)

    def _fill_rows(self) -> list[QTreeWidgetItem]:
        """A forrás és a húzás vége közötti látható előadósorok (a forrással együtt)."""
        if self._fill_src is None or self._fill_end is None:
            return []
        start, end = self._fill_src, self._fill_end
        down = self.tree.indexFromItem(start).row() <= self.tree.indexFromItem(end).row()
        step = self.tree.itemBelow if down else self.tree.itemAbove
        rows, item = [], start
        while item is not None:
            if item.parent() is None:
                rows.append(item)
            if item is end:
                break
            item = step(item)
        return rows

    def in_fill_range(self, index) -> bool:
        if self._fill_src is None or index.column() != self._fill_col:
            return False
        return self.tree.itemFromIndex(index) in self._fill_rows()[1:]

    def _fill_target(self, y: int) -> None:
        """A húzás vége az egér alatti előadósor (albumsor fölött a hozzá tartozó előadó)."""
        vp = self.tree.viewport()
        y = max(1, min(y, vp.height() - 2))
        item = self.tree.itemAt(10, y)
        if item is None:
            return
        if item.parent() is not None:
            item = item.parent()
        if item is not self._fill_end:
            self._fill_end = item
            vp.update()

    def _fill_autoscroll(self) -> None:
        if self._fill_src is None:
            self._scroll_timer.stop()
            return
        vp = self.tree.viewport()
        y = vp.mapFromGlobal(QCursor.pos()).y()
        bar = self.tree.verticalScrollBar()
        if y < 0:
            bar.setValue(bar.value() - bar.singleStep())
        elif y > vp.height():
            bar.setValue(bar.value() + bar.singleStep())
        else:
            return
        self._fill_target(y)

    def _finish_fill(self) -> None:
        rows = self._fill_rows()
        src, col = self._fill_src, self._fill_col
        self._fill_src = self._fill_end = None
        self._scroll_timer.stop()
        self.tree.viewport().update()
        targets = rows[1:]
        if not targets:
            return
        key = self.field_for_column(col)
        value = src.text(col)
        self._store([r.data(ARTIST_COL, ARTIST_ROLE) for r in targets], key, value)
        self._show_values(targets, key, [value] * len(targets))
        self.tree.setCurrentItem(src, col)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is not self.tree.viewport():
            return super().eventFilter(obj, event)
        kind = event.type()
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            rect = self.handle_rect()
            if rect is not None and rect.adjusted(-3, -3, 3, 3).contains(event.position().toPoint()):
                index = self._handle_index()
                self._fill_src = self._fill_end = self.tree.itemFromIndex(index)
                self._fill_col = index.column()
                self._scroll_timer.start()
                return True
        elif kind == QEvent.MouseMove:
            pos = event.position().toPoint()
            if self._fill_src is not None:
                self._fill_target(pos.y())
                return True
            rect = self.handle_rect()
            near = rect is not None and rect.adjusted(-3, -3, 3, 3).contains(pos)
            if near:
                obj.setCursor(Qt.CrossCursor)
            else:
                obj.unsetCursor()
        elif kind == QEvent.MouseButtonRelease and self._fill_src is not None:
            self._finish_fill()
            return True
        return super().eventFilter(obj, event)

    def _ask_for_selected(self, key: str, title: str) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        current = {r.text(FIELD_COLS[key]) for r in rows}
        known = self.registry.values(key)
        start = current.pop() if len(current) == 1 else ""
        options = known if start in known or not start else [start, *known]
        what = rows[0].text(ARTIST_COL) if len(rows) == 1 else f"{len(rows)} előadó"
        value, ok = QInputDialog.getItem(self, title, f"{title} – {what}:", options or [""],
                                         options.index(start) if start in options else 0, True)
        if ok:
            self._set_for_selected(key, value)

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is not None and item.parent() is not None:
            item = item.parent()
            item.setSelected(True)
        rows = self._selected_rows()
        if not rows:
            return
        menu = QMenu(self)
        what = "" if len(rows) == 1 else f" ({len(rows)} előadó)"
        for key, title in FIELDS:
            menu.addAction(f"{title} megadása…{what}").triggered.connect(
                lambda _c=False, k=key, t=title: self._ask_for_selected(k, t))
            if any(r.text(FIELD_COLS[key]) for r in rows):
                menu.addAction(f"{title} törlése{what}").triggered.connect(
                    lambda _c=False, k=key: self._set_for_selected(k, ""))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    # ---------- ablak ----------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._settings.setValue("storage/geometry", self.saveGeometry())
        self._settings.setValue("storage/header2", self.tree.header().saveState())
        super().hideEvent(event)
