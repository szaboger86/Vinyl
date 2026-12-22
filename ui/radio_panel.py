"""Online Rádió: állomások listában vagy kártyákon, a bal oldali csoportok és a jobb oldali infó."""

import zlib
from datetime import datetime
from html import escape

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, QUrl, QUrlQuery, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library.radio import GROUPS, Station
from ui import style

LAYOUTS = ("list", "cards")
ROLE = Qt.UserRole
CARD_MIN, CARD_H, CARD_GAP, ART_H = 190, 216, 12, 92
COL_NO, COL_NAME, COL_GENRE, COL_QUALITY, COL_STATE, COL_FAV = range(6)

ART_COLORS = [
    ("#6b3f2a", "#c98d4b"), ("#1f4e6b", "#4fa3b8"), ("#4a2f66", "#a268b5"),
    ("#2b5a48", "#6fae83"), ("#6b2a3a", "#c4657a"), ("#33415f", "#7488b8"),
    ("#5d5324", "#b8a24a"), ("#285b60", "#63b3a8"),
]


def saved_layout(settings) -> str:
    value = settings.value("radio/layout", "list")
    return value if value in LAYOUTS else "list"


def _initials(name: str) -> str:
    words = [w for w in name.replace(":", " ").split() if w.lower() not in ("rádió", "radio", "fm")]
    if len(words) > 1:  # a frekvencia nem a név része („Klasszik Rádió 92.1”)
        words = [w for w in words if not w[0].isdigit()] or words
    return "".join(w[0] for w in words[:2]).upper() or name[:1].upper()


def paint_art(p: QPainter, rect: QRectF, name: str, tile: bool = True) -> None:
    """Az állomás képe: a nevéből képzett (mindig ugyanolyan) színátmenet rádióhullámokkal.
    A valódi logók helye; ahol nem lesz logó, ott ez marad."""
    c1, c2 = ART_COLORS[zlib.crc32(name.encode()) % len(ART_COLORS)]
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0, QColor(c1))
    grad.setColorAt(1, QColor(c2))
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipRect(rect, Qt.IntersectClip)
    p.fillRect(rect, grad)
    h = rect.height()
    if tile:
        p.setBrush(Qt.NoBrush)
        for i in range(1, 7):
            p.setPen(QPen(QColor(255, 255, 255, 48 - i * 6), 2))
            r = h * 0.28 * i
            p.drawEllipse(QRectF(rect.right() - h * 0.5 - r, rect.center().y() - r, 2 * r, 2 * r))
        side = h * 0.56
        box = QRectF(rect.x() + 12, rect.center().y() - side / 2, side, side)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 235))
        p.drawRoundedRect(box, 7, 7)
        color = QColor(c1)
    else:
        side, box, color = h, rect, QColor("#ffffff")
    font = QFont(p.font())
    font.setPixelSize(max(int(side * 0.42), 8))
    font.setBold(True)
    p.setFont(font)
    p.setPen(color)
    p.drawText(box, Qt.AlignCenter, _initials(name))
    p.restore()


def station_pixmap(name: str, size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), 5, 5)
    p.setClipPath(path)
    paint_art(p, QRectF(0, 0, size, size), name, tile=False)
    p.end()
    return pm


def _star(p: QPainter, rect: QRect, on: bool) -> None:
    font = QFont(p.font())
    font.setPixelSize(18)
    p.setFont(font)
    p.setPen(QColor(style.ACCENT if on else style.TEXT2))
    p.drawText(rect, Qt.AlignCenter, "★" if on else "☆")


class _RowDelegate(QStyledItemDelegate):
    """A lista egy cellája. Az éppen „szóló” állomás sora borostyán."""

    def __init__(self, panel: "RadioPanel") -> None:
        super().__init__(panel)
        self.panel = panel

    def sizeHint(self, _option, _index):  # noqa: N802
        return QSize(40, 34)

    def paint(self, p: QPainter, option, index) -> None:
        st: Station = index.siblingAtColumn(0).data(ROLE)
        active = st is self.panel.active
        rect, col = option.rect, index.column()
        p.save()
        accent = QColor(style.ACCENT)
        if active or option.state & QStyle.State_Selected:
            fill = QColor(accent)
            fill.setAlphaF(0.18 if active else 0.08)
            p.fillRect(rect, fill)
        elif option.state & QStyle.State_MouseOver:
            p.fillRect(rect, QColor(style.BG2))
        p.setPen(QColor(style.LINE))
        p.drawLine(rect.bottomLeft(), rect.bottomRight())
        if active and col == COL_NO:
            p.fillRect(QRect(rect.x(), rect.y(), 3, rect.height()), accent)
        if col == COL_FAV:
            _star(p, rect, st.favorite)
        else:
            main = col == COL_NAME
            p.setPen(accent if active else QColor(style.TEXT0 if main else style.TEXT1))
            if active and main:
                font = QFont(p.font())
                font.setBold(True)
                p.setFont(font)
            box = rect.adjusted(10, 0, -8, 0)
            text = p.fontMetrics().elidedText(index.data() or "", Qt.ElideRight, box.width())
            p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, text)
        p.restore()


class _CardDelegate(QStyledItemDelegate):
    """Egy állomáskártya: kép, név, címkék, műsor, lejátszás- és kedvenc-gomb."""

    def __init__(self, panel: "RadioPanel") -> None:
        super().__init__(panel)
        self.panel = panel

    @staticmethod
    def card_rect(cell: QRect) -> QRect:
        half = CARD_GAP // 2
        return cell.adjusted(half, half, -half, -half)

    @classmethod
    def play_rect(cls, cell: QRect) -> QRect:
        c = cls.card_rect(cell)
        return QRect(c.x() + 12, c.bottom() - 38, 28, 28)

    @classmethod
    def star_rect(cls, cell: QRect) -> QRect:
        c = cls.card_rect(cell)
        return QRect(c.right() - 40, c.bottom() - 38, 28, 28)

    def sizeHint(self, _option, _index):  # noqa: N802
        return self.panel.cards.gridSize()

    def _badge(self, p: QPainter, x: int, y: int, text: str, color: QColor) -> int:
        w = p.fontMetrics().horizontalAdvance(text) + 12
        fill = QColor(color)
        fill.setAlphaF(0.18)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(QRect(x, y, w, 18), 4, 4)
        p.setPen(color)
        p.drawText(QRect(x, y, w, 18), Qt.AlignCenter, text)
        return x + w + 6

    def paint(self, p: QPainter, option, index) -> None:
        st: Station = index.data(ROLE)
        active = st is self.panel.active
        card = self.card_rect(option.rect)
        accent = QColor(style.ACCENT)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(card), 8, 8)
        hover = bool(option.state & QStyle.State_MouseOver)
        p.fillPath(path, QColor(style.BG2 if hover or active else style.BG1))
        p.save()
        p.setClipPath(path)
        paint_art(p, QRectF(card.x(), card.y(), card.width(), ART_H), st.name)
        p.restore()

        x, w = card.x() + 12, card.width() - 24
        y = card.y() + ART_H + 8
        font = QFont(p.font())
        font.setPixelSize(14)
        font.setBold(True)
        p.setFont(font)
        p.setPen(accent if active else QColor(style.TEXT0))
        p.drawText(QRect(x, y, w, 20), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(st.name, Qt.ElideRight, w))
        font.setPixelSize(10)
        p.setFont(font)
        bx = self._badge(p, x, y + 24, "ÉLŐ", accent)
        self._badge(p, bx, y + 24, st.quality, accent if st.hd else QColor(style.TEXT1))
        font.setPixelSize(12)
        font.setBold(False)
        p.setFont(font)
        # a „most szól” szöveget csak a hallgatott állomás adja: a többinél a műfaj látszik
        line = (st.now or st.genre) if active else st.genre
        p.setPen(QColor(style.TEXT0 if active else style.TEXT1))
        p.drawText(QRect(x, y + 47, w, 18), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(line, Qt.ElideRight, w))

        play = self.play_rect(option.rect)
        p.setPen(Qt.NoPen if active else QPen(QColor(style.BORDER), 1))
        p.setBrush(accent if active else Qt.NoBrush)
        p.drawEllipse(play)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(style.BG0 if active else style.TEXT0))
        cx, cy = play.center().x() + 1, play.center().y() + 1
        if active and self.panel.running:
            p.drawRect(cx - 5, cy - 6, 4, 12)
            p.drawRect(cx + 1, cy - 6, 4, 12)
        else:
            tri = QPainterPath()
            tri.moveTo(cx - 3, cy - 6)
            tri.lineTo(cx + 6, cy)
            tri.lineTo(cx - 3, cy + 6)
            p.drawPath(tri)
        _star(p, self.star_rect(option.rect), st.favorite)

        selected = bool(option.state & QStyle.State_Selected)
        border = accent if active else QColor(style.BORDER if selected or hover else style.LINE)
        p.setPen(QPen(border, 1.5 if active else 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.restore()


class _CardGrid(QListWidget):
    """Kártyarács: annyi oszlop, amennyi kifér, és a kártyák kitöltik a szélességet."""

    play_clicked = Signal(object)
    star_clicked = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)  # ne ugráljon a szélesség
        self.setGridSize(QSize(CARD_MIN + CARD_GAP, CARD_H + CARD_GAP))

    def resizeEvent(self, event) -> None:  # noqa: N802
        width = self.viewport().width() - 2
        columns = max(width // (CARD_MIN + CARD_GAP), 1)
        self.setGridSize(QSize(width // columns, CARD_H + CARD_GAP))
        super().resizeEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        item = self.itemAt(event.position().toPoint())
        if event.button() != Qt.LeftButton or not item:
            return
        cell, pos = self.visualItemRect(item), event.position().toPoint()
        if _CardDelegate.play_rect(cell).contains(pos):
            self.play_clicked.emit(item.data(ROLE))
        elif _CardDelegate.star_rect(cell).contains(pos):
            self.star_clicked.emit(item.data(ROLE))

    def on_button(self, pos) -> bool:
        item = self.itemAt(pos)
        if not item:
            return False
        cell = self.visualItemRect(item)
        return _CardDelegate.play_rect(cell).contains(pos) or _CardDelegate.star_rect(cell).contains(pos)


class RadioPanel(QWidget):
    """A középső rész rádiónézete. A két elrendezés ugyanazt a szűrt állomáslistát mutatja."""

    selected = Signal(object)       # Station: erről szól a jobb oldali infó
    activated = Signal(object)      # Station: ezt indítsa el a főablak
    toggled = Signal(object)        # Station: a kártya ▶/⏸ gombja
    layout_changed = Signal(str)
    favorite_changed = Signal(object)  # Station
    add_requested = Signal()        # saját stream felvétele
    edit_requested = Signal(object)
    delete_requested = Signal(object)

    def __init__(self, stations: list[Station], layout: str, parent=None) -> None:
        super().__init__(parent)
        self.stations = stations
        self.active: Station | None = None
        self.running = False        # az aktív állomás szól (vagy csatlakozik), nincs leállítva
        self.category = "all"
        self.chip = "all"
        self.query = ""
        self._shown: list[Station] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(24, 14, 24, 10)
        head.setSpacing(12)
        title = QLabel("Online Rádió")
        title.setObjectName("title")
        self.sub = QLabel()
        self.sub.setObjectName("dim")
        head.addWidget(title)
        head.addWidget(self.sub, 0, Qt.AlignBottom)
        head.addStretch(1)
        self.add_btn = QPushButton("＋  Saját stream")
        self.add_btn.setToolTip("Saját rádióstream felvétele a címével")
        self.add_btn.clicked.connect(self.add_requested.emit)
        head.addWidget(self.add_btn)
        self.layout_buttons = {}
        layout_group = QButtonGroup(self)
        for key, text, tip in (("list", "☰  Lista", "Állomások táblázatban"),
                               ("cards", "▦  Kártyák", "Állomások kártyákon")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, k=key: self._pick_layout(k))
            layout_group.addButton(b)
            head.addWidget(b)
            self.layout_buttons[key] = b
        lay.addLayout(head)
        line = QFrame()
        line.setObjectName("sep")
        line.setFixedHeight(1)
        lay.addWidget(line)

        chips = QHBoxLayout()
        chips.setContentsMargins(24, 10, 24, 8)
        chips.setSpacing(6)
        chip_group = QButtonGroup(self)
        for key, text in (("all", "Összes"), ("fav", "Kedvencek"), ("music", "Zene"),
                          ("talk", "Beszélgetős"), ("hd", "HD hang")):
            b = QPushButton(text)
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.clicked.connect(lambda _c=False, k=key: self._set_chip(k))
            chip_group.addButton(b)
            chips.addWidget(b)
        chips.addStretch(1)
        lay.addLayout(chips)

        self.table = QTreeWidget()
        self.table.setProperty("card", True)
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setMouseTracking(True)
        self.table.setAllColumnsShowFocus(True)
        self.table.setHeaderLabels(["#", "ÁLLOMÁS", "MŰFAJ", "MINŐSÉG", "ÁLLAPOT", "KEDVENC"])
        self.table.setItemDelegate(_RowDelegate(self))
        header = self.table.header()
        header.setStretchLastSection(False)
        header.setSectionsMovable(False)
        header.setMinimumSectionSize(40)
        for col, width in ((COL_NO, 44), (COL_QUALITY, 125), (COL_STATE, 74), (COL_FAV, 80)):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
            header.resizeSection(col, width)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_GENRE, QHeaderView.Stretch)
        self.table.itemClicked.connect(
            lambda it, col: self.toggle_favorite(it.data(0, ROLE)) if col == COL_FAV else None)
        self.table.itemDoubleClicked.connect(
            lambda it, col: self.activated.emit(it.data(0, ROLE)) if col != COL_FAV else None)
        self.table.currentItemChanged.connect(
            lambda it, _old: self.selected.emit(it.data(0, ROLE)) if it else None)

        self.cards = _CardGrid()
        self.cards.setItemDelegate(_CardDelegate(self))
        self.cards.play_clicked.connect(self.toggled.emit)
        self.cards.star_clicked.connect(self.toggle_favorite)
        self.cards.viewport().installEventFilter(self)
        self.cards.currentItemChanged.connect(
            lambda it, _old: self.selected.emit(it.data(ROLE)) if it else None)

        for view in (self.table, self.cards):
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(lambda pos, v=view: self._menu(v, pos))
        self.empty = QLabel()
        self.empty.setObjectName("dim")
        self.empty.setAlignment(Qt.AlignCenter)
        self.stack = QStackedWidget()
        for w in (self.table, self.cards, self.empty):
            self.stack.addWidget(w)
        body = QVBoxLayout()
        body.setContentsMargins(18, 0, 18, 10)
        body.addWidget(self.stack)
        lay.addLayout(body, 1)
        self.set_layout(layout)
        self.refresh()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        # dupla kattintás a kártyára indít; a kártya gombjain a második kattintás ne számítson
        if obj is self.cards.viewport() and event.type() == QEvent.MouseButtonDblClick:
            pos = event.position().toPoint()
            item = self.cards.itemAt(pos)
            if item and event.button() == Qt.LeftButton and not self.cards.on_button(pos):
                self.activated.emit(item.data(ROLE))
            return True
        return super().eventFilter(obj, event)

    def _menu(self, view, pos) -> None:
        item = view.itemAt(pos)
        if not item:
            return
        st: Station = item.data(0, ROLE) if view is self.table else item.data(ROLE)
        menu = QMenu(self)
        playing = st is self.active and self.running
        menu.addAction("Leállítás" if playing else "Lejátszás").triggered.connect(lambda: self.toggled.emit(st))
        menu.addAction("Törlés a kedvencekből" if st.favorite else "Hozzáadás a kedvencekhez") \
            .triggered.connect(lambda: self.toggle_favorite(st))
        menu.addAction("Stream címének másolása").triggered.connect(
            lambda: QGuiApplication.clipboard().setText(st.url))
        if st.own:
            menu.addSeparator()
            menu.addAction("Szerkesztés…").triggered.connect(lambda: self.edit_requested.emit(st))
            menu.addAction("Törlés…").triggered.connect(lambda: self.delete_requested.emit(st))
        menu.exec(view.viewport().mapToGlobal(pos))

    # ---------- elrendezés ----------
    def _pick_layout(self, layout: str) -> None:
        self.set_layout(layout)
        self.layout_changed.emit(layout)

    def set_layout(self, layout: str) -> None:
        self.layout_mode = layout
        self.layout_buttons[layout].setChecked(True)
        self._show_page()

    def _show_page(self) -> None:
        self.stack.setCurrentIndex(LAYOUTS.index(self.layout_mode) if self._shown else 2)

    # ---------- szűrés ----------
    def set_category(self, category: str) -> None:
        self.category = category
        self.refresh()

    def set_query(self, query: str) -> None:
        self.query = query
        self.refresh()

    def _set_chip(self, chip: str) -> None:
        self.chip = chip
        self.refresh()

    def in_category(self, st: Station, category: str) -> bool:
        kind, _, value = category.partition(":")
        return {"all": True, "fav": st.favorite, "hu": st.country == "HU",
                "world": st.country not in ("", "HU"), "own": st.own,
                "genre": st.group == value if value else bool(st.group)}[kind]

    def _matches(self, st: Station) -> bool:
        chip = {"all": True, "fav": st.favorite, "music": not st.talk, "talk": st.talk, "hd": st.hd}
        words = self.query.lower().split()
        text = f"{st.name} {st.genre} {st.group}".lower()
        return self.in_category(st, self.category) and chip[self.chip] and all(w in text for w in words)

    def refresh(self) -> None:
        """A két nézet újratöltése a szűrés szerint; a kijelölés megmarad, ha még látszik."""
        current = self.current()
        self._shown = [st for st in self.stations if self._matches(st)]
        for view in (self.table, self.cards):
            view.blockSignals(True)
            view.clear()
        for i, st in enumerate(self._shown):
            row = QTreeWidgetItem([f"{i + 1:02d}", st.name, st.genre, st.quality, "Élő", ""])
            row.setData(0, ROLE, st)
            row.setToolTip(COL_FAV, "Kedvenc be/ki")
            self.table.addTopLevelItem(row)
            card = QListWidgetItem()
            card.setData(ROLE, st)
            card.setToolTip(st.name)
            self.cards.addItem(card)
            if st is current:
                self.table.setCurrentItem(row)
                self.cards.setCurrentItem(card)
        for view in (self.table, self.cards):
            view.blockSignals(False)
        shown, total = len(self._shown), len(self.stations)
        count = f"{total}" if shown == total else f"{shown} / {total}"
        self.sub.setText(f"{count} állomás")
        no_own = self.category == "own" and not any(st.own for st in self.stations)
        no_fav = "fav" in (self.category, self.chip) and not any(st.favorite for st in self.stations)
        self.empty.setText("Még nincs saját streamed. A „Saját stream” gombbal vehetsz fel egyet." if no_own
                           else "Még nincs kedvenced. A csillagra kattintva jelölhetsz meg állomást." if no_fav
                           else "Nincs ilyen állomás")
        self._show_page()

    def current(self) -> Station | None:
        """A látható nézetben kijelölt állomás."""
        if self.layout_mode == "cards":
            item = self.cards.currentItem()
            return item.data(ROLE) if item else None
        item = self.table.currentItem()
        return item.data(0, ROLE) if item else None

    # ---------- állapot ----------
    def toggle_favorite(self, st: Station) -> None:
        st.favorite = not st.favorite
        self.refresh()
        self.favorite_changed.emit(st)

    def set_active(self, st: Station | None, running: bool = False) -> None:
        self.active, self.running = st, running
        self.table.viewport().update()
        self.cards.viewport().update()

    def neighbour(self, step: int) -> Station | None:
        """A lista előző/következő állomása (körbeér)."""
        if not self._shown:
            return None
        if self.active not in self._shown:
            return self._shown[0]
        return self._shown[(self._shown.index(self.active) + step) % len(self._shown)]


class RadioTree(QTreeWidget):
    """A bal oldali csoportok; a jobb szélen az állomások száma."""

    category_changed = Signal(str)

    def __init__(self, panel: RadioPanel, parent=None) -> None:
        super().__init__(parent)
        self._panel = panel
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.setIndentation(16)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self._items: dict[str, QTreeWidgetItem] = {}
        for key, text in (("all", "Összes állomás"), ("fav", "Kedvencek"), ("hu", "Magyar rádiók"),
                          ("world", "Világ / Nemzetközi"), ("genre", "Műfajok"), ("own", "Saját streamek")):
            self._add(key, text, self.invisibleRootItem())
        for group in GROUPS:
            self._add(f"genre:{group}", group, self._items["genre"])
        self._items["genre"].setExpanded(True)
        self.refresh_counts()
        self.setCurrentItem(self._items["all"])
        self.currentItemChanged.connect(
            lambda it, _old: self.category_changed.emit(it.data(0, ROLE)) if it else None)

    def _add(self, key: str, text: str, parent: QTreeWidgetItem) -> None:
        item = QTreeWidgetItem(parent, [text])
        item.setData(0, ROLE, key)
        item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        self._items[key] = item

    def refresh_counts(self) -> None:
        for key, item in self._items.items():
            item.setText(1, f"{sum(self._panel.in_category(s, key) for s in self._panel.stations)} ")


class RadioSide(QWidget):
    """A jobb panel rádiónézetben: fent az előzmények (állomások vagy hallott számok), alul a kijelölt állomás adatai."""

    station_activated = Signal(object)
    history_cleared = Signal()
    songs_cleared = Signal()
    HISTORY = 20
    SONGS = 200

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._station: Station | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._section(lay, "ELŐZMÉNYEK")
        self.history = QListWidget()
        self.history.setIconSize(QSize(34, 34))
        self.history.itemDoubleClicked.connect(lambda it: self.station_activated.emit(it.data(ROLE)))
        self.history.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self._history_menu)
        self.songs = QListWidget()
        self.songs.setIconSize(QSize(34, 34))
        self.songs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.songs.customContextMenuRequested.connect(self._songs_menu)
        self.history_pages = QStackedWidget()
        tabs = QHBoxLayout()
        tabs.setContentsMargins(12, 8, 12, 8)
        tabs.setSpacing(6)
        self.history_tabs = QButtonGroup(self)
        for i, (text, tip, view) in enumerate((
                ("Állomások", "A legutóbb hallgatott állomások", self.history),
                ("Hallott számok", "A rádióban hallott számok, ha az állomás közli a címet", self.songs))):
            b = QPushButton(text)
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setToolTip(tip)
            self.history_tabs.addButton(b, i)
            tabs.addWidget(b)
            self.history_pages.addWidget(view)
        tabs.addStretch(1)
        self.history_tabs.idClicked.connect(self.history_pages.setCurrentIndex)
        lay.addLayout(tabs)
        lay.addWidget(self.history_pages, 1)
        self._sep(lay)
        self._section(lay, "ÁLLOMÁS")
        info = QVBoxLayout()
        info.setContentsMargins(14, 12, 14, 14)
        info.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.logo = QLabel()
        self.logo.setFixedSize(52, 52)
        self.name = QLabel()
        self.name.setWordWrap(True)
        self.name.setStyleSheet("font-size: 15px; font-weight: 600;")
        top.addWidget(self.logo)
        top.addWidget(self.name, 1)
        info.addLayout(top)
        self.details = QLabel()
        self.details.setTextFormat(Qt.RichText)
        self.details.setWordWrap(True)
        info.addWidget(self.details)
        lay.addLayout(info)
        self.show_station(None)

    @staticmethod
    def _sep(lay: QVBoxLayout) -> None:
        line = QFrame()
        line.setObjectName("sep")
        line.setFixedHeight(1)
        lay.addWidget(line)

    def _section(self, lay: QVBoxLayout, text: str) -> None:
        label = QLabel(f"  {text}")
        label.setObjectName("sectionTitle")
        label.setFixedHeight(32)
        lay.addWidget(label)
        self._sep(lay)

    def show_station(self, st: Station | None) -> None:
        self._station = st
        self.logo.setVisible(st is not None)
        if st is None:
            self.name.setText("")
            self.details.setText(f'<span style="color:{style.TEXT2}">Válassz egy állomást.</span>')
            return
        self.logo.setPixmap(station_pixmap(st.name, 52))
        self.name.setText(st.name)
        rows = (("Most szól", st.now), ("Műfaj", st.genre), ("Minőség", st.quality), ("Stream", st.url))
        self.details.setText("".join(
            f'<p style="margin:0 0 7px 0"><span style="color:{style.TEXT2}; font-size:11px">{label}</span>'
            # nulla széles törési pontok: a hosszú cím szóköz nélkül is tördelhető legyen
            f"<br>{escape(value).replace('/', '/&#8203;')}</p>" for label, value in rows if value))

    def station_changed(self, st: Station) -> None:
        """Az állomás adata („most szól”) megváltozott: frissít, ha épp ez látszik."""
        if st is self._station:
            self.show_station(st)

    def _history_menu(self, pos) -> None:
        if self.history.count():
            menu = QMenu(self)
            menu.addAction("Előzmények törlése").triggered.connect(self._clear_history)
            menu.exec(self.history.viewport().mapToGlobal(pos))

    def _clear_history(self) -> None:
        self.history.clear()
        self.history_cleared.emit()

    def forget(self, st: Station) -> None:
        """A törölt állomás eltűnik az előzményekből és az adatok közül."""
        self._drop_history(st)
        if st is self._station:
            self.show_station(None)

    def rename_history(self, st: Station) -> None:
        for i in range(self.history.count()):
            item = self.history.item(i)
            if item.data(ROLE) is st:
                item.setIcon(QIcon(station_pixmap(st.name, 34)))
                item.setText(f"{st.name}\n{st.genre}")

    def _drop_history(self, st: Station) -> None:
        for i in range(self.history.count()):
            if self.history.item(i).data(ROLE) is st:
                self.history.takeItem(i)
                break

    def add_history(self, st: Station) -> None:
        self._drop_history(st)
        item = QListWidgetItem(QIcon(station_pixmap(st.name, 34)), f"{st.name}\n{st.genre}")
        item.setData(ROLE, st)
        self.history.insertItem(0, item)
        while self.history.count() > self.HISTORY:
            self.history.takeItem(self.history.count() - 1)

    # ---------- hallott számok ----------
    def add_song(self, when: float, station: str, title: str) -> None:
        at = datetime.fromtimestamp(when)
        item = QListWidgetItem(QIcon(station_pixmap(station, 34)),
                               f"{title}\n{station} · {at.month}. {at.day}. {at:%H:%M}")
        item.setData(ROLE, title)
        item.setToolTip(title)
        self.songs.insertItem(0, item)
        while self.songs.count() > self.SONGS:
            self.songs.takeItem(self.songs.count() - 1)

    def _songs_menu(self, pos) -> None:
        if not self.songs.count():
            return
        menu = QMenu(self)
        item = self.songs.itemAt(pos)
        if item:
            title = item.data(ROLE)
            menu.addAction("Előadó és cím másolása").triggered.connect(
                lambda: QGuiApplication.clipboard().setText(title))
            menu.addAction("Keresés a YouTube-on").triggered.connect(lambda: self._search(title))
            menu.addSeparator()
        menu.addAction("Hallott számok törlése").triggered.connect(self._clear_songs)
        menu.exec(self.songs.viewport().mapToGlobal(pos))

    @staticmethod
    def _search(title: str) -> None:
        query = QUrlQuery()
        query.addQueryItem("search_query", QUrl.toPercentEncoding(title.replace(" – ", " ")).data().decode())
        url = QUrl("https://www.youtube.com/results")
        url.setQuery(query)
        QDesktopServices.openUrl(url)

    def _clear_songs(self) -> None:
        self.songs.clear()
        self.songs_cleared.emit()

    def refresh_style(self) -> None:
        self.show_station(self._station)
