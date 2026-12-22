"""☰ → Duplikátumok eltávolítása: melyik példány maradjon.

A lejátszási lista helyén vagy külön ablakban; a ⧉ gomb vált a kettő között."""

import os

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library.duplicates import Copy
from ui import style

COPY_ROLE = Qt.UserRole
COLUMNS = ("Megtartom", "Formátum", "Idő", "Méret", "Mappa")  # a külön ablakban


def _time(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}" if seconds else "–"


def _size(size: int | None) -> str:
    return "nincs meg" if size is None else f"{size / 1024 / 1024:.1f} MB".replace(".", ",")


class _Delegate(QStyledItemDelegate):
    """A főablakban: a teljes szöveg látszik, szükség szerint több sorban; a példányoknál alatta a formátum
    (a megszokott színével), az idő és a méret."""

    WRAP = Qt.AlignLeft | Qt.AlignTop | Qt.TextWrapAnywhere
    PAD = 5

    def _height(self, font: QFont, width: int, text: str) -> int:
        return QFontMetrics(font).boundingRect(QRect(0, 0, max(width, 40), 10000), self.WRAP, text).height()

    def _text_rect(self, opt: QStyleOptionViewItem) -> QRect:
        return opt.widget.style().subElementRect(QStyle.SE_ItemViewItemText, opt, opt.widget)

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        tree = opt.widget
        depth = 2 if index.parent().isValid() else 1
        width = tree.viewport().width()
        opt.rect = QRect(0, 0, width - depth * tree.indentation(), 40)
        height = self._height(opt.font, self._text_rect(opt).width(), opt.text) + 2 * self.PAD
        if index.data(COPY_ROLE):
            height += opt.fontMetrics.height() + 2
        return QSize(0, height)

    def paint(self, p, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        rect = self._text_rect(opt).adjusted(0, self.PAD, 0, 0)
        rect.setTop(opt.rect.top() + self.PAD)
        rect.setBottom(opt.rect.bottom())
        text, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, p, opt.widget)  # háttér, jelölőnégyzet
        copy = index.data(COPY_ROLE)
        p.save()
        p.setClipRect(opt.rect)
        font = QFont(opt.font)
        font.setStrikeOut(copy is not None and not copy.keep)
        p.setFont(font)
        p.setPen(QColor(style.TEXT0 if copy is None or copy.keep else style.TEXT2))
        p.drawText(rect, self.WRAP, text)
        if copy:
            rect.translate(0, self._height(opt.font, rect.width(), text) + 2)
            p.setFont(opt.font)
            p.setPen(QColor(style.FORMAT_COLORS.get(copy.fmt, style.FORMAT_OTHER)))
            p.drawText(rect, Qt.AlignLeft | Qt.AlignTop, copy.fmt)
            rect.setLeft(rect.left() + opt.fontMetrics.horizontalAdvance(copy.fmt))
            p.setPen(QColor(style.TEXT2))
            p.drawText(rect, Qt.AlignLeft | Qt.AlignTop, f"  ·  {_time(copy.duration)}  ·  {_size(copy.size)}")
        p.restore()


class _Tree(QTreeWidget):
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.scheduleDelayedItemsLayout()  # más szélességnél máshol törnek a sorok


class DuplicatesPanel(QWidget):
    """Csak a választást intézi, a listát a főablak
    módosítja: `apply_requested` után `groups` és `trash_cb` mondja meg, mi legyen."""

    apply_requested = Signal()
    close_requested = Signal()
    window_toggled = Signal()  # a ⧉ gomb: külön ablakba vagy vissza a főablakba

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.groups: list[list[Copy]] = []
        self._updating = False
        self._windowed = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(32)
        hrow = QHBoxLayout(head)
        hrow.setContentsMargins(10, 0, 4, 0)
        title = QLabel("DUPLIKÁTUMOK")
        title.setObjectName("sectionTitle")
        self.window_btn = QPushButton("⧉")
        self.window_btn.setObjectName("flat")
        self.window_btn.clicked.connect(self.window_toggled)
        close = self.close_btn = QPushButton("✕")
        close.setObjectName("flat")
        close.setToolTip("Vissza a Lejátszási listához")
        close.clicked.connect(self.close_requested)
        hrow.addWidget(title, 1)
        hrow.addWidget(self.window_btn)
        hrow.addWidget(close)
        lay.addWidget(head)
        line = QFrame()
        line.setObjectName("sep")
        line.setFixedHeight(1)
        lay.addWidget(line)

        body = QVBoxLayout()
        body.setContentsMargins(10, 8, 10, 10)
        body.setSpacing(8)
        lay.addLayout(body, 1)
        hint = QLabel("A bejelölt példány marad, az áthúzott kikerül a listáról. "
                      "Dupla kattintás: csak az marad.")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        body.addWidget(hint)

        self.tree = _Tree()
        self._wrapped, self._plain = _Delegate(self.tree), QStyledItemDelegate(self.tree)
        self.tree.setProperty("checks", True)  # látható jelölőnégyzetek (ui.style)
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setTextElideMode(Qt.ElideMiddle)
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(8)
        self.tree.setItemsExpandable(False)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setVerticalScrollMode(QTreeWidget.ScrollPerPixel)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemDoubleClicked.connect(self._keep_only)
        body.addWidget(self.tree, 1)

        self.trash_cb = QCheckBox("A fájlt is törölje (Lomtárba)")
        self.trash_cb.setToolTip("A kivett számok fájljai a Lomtárba kerülnek, és a zenetárból is "
                                 "kikerülnek. Előtte megerősítést kér.")
        body.addWidget(self.trash_cb)
        self.summary = QLabel()
        self.summary.setObjectName("dim")
        self.summary.setWordWrap(True)
        body.addWidget(self.summary)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("Mégse")
        self.cancel_btn.clicked.connect(self.close_requested)
        self.apply_btn = QPushButton("Végrehajtás")
        self.apply_btn.clicked.connect(self.apply_requested)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.apply_btn)
        body.addLayout(buttons)
        for btn in (self.window_btn, close, self.cancel_btn, self.apply_btn):
            btn.setAutoDefault(False)  # a külön ablakban az Enter ne hajtson végre semmit
        self.set_windowed(False)

    def set_windowed(self, on: bool) -> None:
        """Külön ablakban táblázat, a levágott szöveghez tooltippel; a főablakban egy oszlop, ahol
        a teljes név tördelve látszik, ezért oda nem kell tooltip."""
        self._windowed = on
        self.tree.setItemDelegate(self._plain if on else self._wrapped)
        self.tree.setHeaderHidden(not on)
        header = self.tree.header()
        header.setStretchLastSection(False)
        for col in range(len(COLUMNS)):
            self.tree.setColumnHidden(col, col > 0 and not on)
            header.setSectionResizeMode(col, QHeaderView.Stretch if col in (0, len(COLUMNS) - 1)
                                        else QHeaderView.ResizeToContents)
        self.close_btn.setVisible(not on)  # az ablaknak saját bezárógombja van
        self.window_btn.setToolTip("Vissza a főablakba" if on else "Megnyitás külön ablakban")
        self._fill()

    def load(self, groups: list[list[Copy]], keep_choices: bool = False) -> None:
        """keep_choices: a lista közben változott; ahol a csoport ugyanaz, a választás megmarad."""
        if keep_choices:
            old = {frozenset(id(c.track) for c in g): {id(c.track): c.keep for c in g} for g in self.groups}
            for g in groups:
                for c in g:
                    chosen = old.get(frozenset(id(x.track) for x in g))
                    if chosen:
                        c.keep = chosen[id(c.track)] or c.sounding
        else:
            self.trash_cb.setChecked(False)
        self.groups = groups
        self._fill()

    def _fill(self) -> None:
        scroll = self.tree.verticalScrollBar().value()
        self._updating = True
        self.tree.clear()
        for copies in self.groups:
            self._add_group(copies)
        self.tree.expandAll()
        self._refresh()
        self.tree.verticalScrollBar().setValue(scroll)

    def _add_group(self, copies: list[Copy]) -> None:
        t = copies[0].track
        top = QTreeWidgetItem([f"{t['artist']} — {t['title']}"])
        if self._windowed:
            top.setToolTip(0, f"{t['artist']} — {t['title']}\nAlbum: {t['album']}")
        top.setFlags(Qt.ItemIsEnabled)
        self.tree.addTopLevelItem(top)
        top.setFirstColumnSpanned(True)
        font = top.font(0)
        font.setBold(True)
        top.setFont(0, font)
        for c in copies:
            folder, name = os.path.split(c.track["path"])
            item = QTreeWidgetItem([("▶ " if c.sounding else "") + name, c.fmt, _time(c.duration),
                                    _size(c.size), folder])
            flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
            item.setFlags(flags if c.sounding else flags | Qt.ItemIsUserCheckable)
            item.setData(0, COPY_ROLE, c)
            tip = f"{name}\n{c.fmt} · {_time(c.duration)} · {_size(c.size)}\nMappa: {folder}"
            if c.sounding:
                tip += "\nEz szól most, ezért nem vehető ki a listáról."
            for col in range(len(COLUMNS)):
                if self._windowed:
                    item.setToolTip(col, tip)
                if 0 < col < len(COLUMNS) - 1:
                    item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            top.addChild(item)

    def _items(self, top: QTreeWidgetItem) -> list[tuple[QTreeWidgetItem, Copy]]:
        return [(top.child(i), top.child(i).data(0, COPY_ROLE)) for i in range(top.childCount())]

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating or column != 0 or item.parent() is None:
            return
        copy = item.data(0, COPY_ROLE)
        copy.keep = item.checkState(0) == Qt.Checked
        copies = [c for _i, c in self._items(item.parent())]
        if not any(c.keep for c in copies):  # legalább egy marad: kettőnél a másik, többnél ugyanez
            others = [c for c in copies if c is not copy]
            (others[0] if len(others) == 1 else copy).keep = True
        self._refresh()

    def _keep_only(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.parent() is None:
            return
        chosen = item.data(0, COPY_ROLE)
        for _i, c in self._items(item.parent()):
            c.keep = c is chosen or c.sounding
        self._refresh()

    def _refresh(self) -> None:
        """A jelölések, a kikerülő sorok áthúzása és az összesítés."""
        self._updating = True
        for n in range(self.tree.topLevelItemCount()):
            for item, c in self._items(self.tree.topLevelItem(n)):
                item.setCheckState(0, Qt.Checked if c.keep else Qt.Unchecked)
                font = item.font(0)
                font.setStrikeOut(self._windowed and not c.keep)  # a főablakban a _Delegate húzza át
                item.setFont(0, font)
        self._updating = False
        self.tree.viewport().update()
        n = len(self.removed())
        self.summary.setText(f"{len(self.groups)} szám szerepel többször · {n} példány kerül ki")
        self.apply_btn.setEnabled(n > 0)

    def removed(self) -> list[dict]:
        return [c.track for copies in self.groups for c in copies if not c.keep]


class DuplicatesWindow(QDialog):
    """A külön ablak: csak keret, a panel költözik bele."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Duplikátumok eltávolítása")
        self.setMinimumSize(520, 340)
        self.resize(860, 520)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(6, 6, 6, 6)
