"""Függőleges fülsáv a bal oldali sáv szélén, mint a böngészőfülek balra fordítva.

A fülek (Helyi, NAS, Rádió) feliratai el vannak forgatva (alulról felfelé olvashatók). A
kiválasztott fül „összenő” a mellette lévő panellel: ugyanolyan a háttere, nincs köztük vonal,
és a csatlakozásnál kifelé ívelő sarkok vannak. Mindig a fül panelje mutatja a fülhöz tartozó
tartalmat (pl. a Helyi fülnél az Előadó · Album · Mappa váltót).

Saját maga rajzol, a színeket festéskor a `style` modulból veszi, így témaváltáskor is helyes.
Jel: changed(kulcs).
"""

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame, QVBoxLayout

from ui import style

STRIP_W = 36
RADIUS = 8      # a fül lekerekített bal sarkai
FLARE = 6       # a panelhez csatlakozó, kifelé ívelő sarkok
TAB_MIN_H = 92  # a fülek egyforma magasak, hacsak a felirat nem hosszabb


class VerticalTab(QAbstractButton):
    """Egy elforgatott feliratú fül."""

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.separator = True  # alatta elválasztó vonal (a kiválasztott fül mellett nincs)
        f = QFont(self.font())
        f.setWeight(QFont.DemiBold)
        self.setFont(f)
        self.setFixedWidth(STRIP_W)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(STRIP_W, max(TAB_MIN_H, self.fontMetrics().horizontalAdvance(self.text()) + 36))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def enterEvent(self, event) -> None:  # noqa: N802
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        on, hover = self.isChecked(), self.underMouse()
        if on:
            # a panellel egybefüggő fül: bal oldalon lekerekítve, jobbra nyitott
            body = QRectF(4, 0.5, w, h - 1)
            path = QPainterPath()
            path.addRoundedRect(body.adjusted(0, 0, RADIUS, 0), RADIUS, RADIUS)
            clip = QPainterPath()
            clip.addRect(QRectF(0, 0, w, h))
            p.fillPath(path.intersected(clip), QColor(style.BG1))
            p.setPen(QPen(QColor(style.LINE), 1))
            p.drawPath(path.intersected(clip))
            # a fül bal szélén a kiemelőszín jelzi a kiválasztottat
            p.fillRect(QRectF(4.5, RADIUS, 2, h - 2 * RADIUS), QColor(style.ACCENT))
        elif hover:
            bg = QColor(style.TEXT0)
            bg.setAlphaF(0.07)
            path = QPainterPath()
            path.addRoundedRect(QRectF(6, 4, w - 10, h - 8), RADIUS - 2, RADIUS - 2)
            p.fillPath(path, bg)
        if self.separator and not on:
            line = QColor(style.TEXT2)
            line.setAlphaF(0.5)
            p.setPen(QPen(line, 1))
            p.drawLine(12, h - 1, w - 8, h - 1)
        if self.hasFocus():
            focus = QColor(style.ACCENT)
            focus.setAlphaF(0.6)
            p.setPen(focus)
            p.drawRect(QRect(5, 2, w - 8, h - 5))
        # alulról felfelé olvasható felirat
        color = style.TEXT0 if on else (style.TEXT0 if hover else style.TEXT1)
        p.setPen(QColor(color))
        p.translate(w / 2 + 2, h / 2)
        p.rotate(-90)
        p.drawText(QRect(-h // 2, -w // 2, h, w), Qt.AlignCenter, self.text())


class SideTabs(QFrame):
    """A fülsáv. tabs: [(kulcs, felirat), …]."""

    changed = Signal(str)

    def __init__(self, tabs, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("sideTabs")
        self.setFixedWidth(STRIP_W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.setSpacing(FLARE)  # a fülek közti résben rajzolódnak a kifelé ívelő sarkok
        self.tabs: dict[str, VerticalTab] = {}
        self.current = ""
        for key, label in tabs:
            tab = VerticalTab(label)
            tab.clicked.connect(lambda _c=False, k=key: self._clicked(k))
            lay.addWidget(tab)
            self.tabs[key] = tab
        lay.addStretch(1)

    def set_current(self, key: str) -> None:
        """Programból állítja a kiválasztott fület (jel nélkül)."""
        self.current = key
        keys = list(self.tabs)
        for i, (k, tab) in enumerate(self.tabs.items()):
            tab.setChecked(k == key)
            nxt = keys[i + 1] if i + 1 < len(keys) else None
            tab.separator = k != key and nxt != key and nxt is not None
            tab.update()
        self.update()

    def _clicked(self, key: str) -> None:
        if key == self.current:
            self.tabs[key].setChecked(True)  # a kiválasztott fülre kattintva se maradjon jelöletlen
            return
        self.set_current(key)
        self.changed.emit(key)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(style.BG0))
        line = QPen(QColor(style.LINE), 1)
        x = w - 0.5
        tab = self.tabs.get(self.current)
        if tab is None or not tab.isVisible():
            p.setPen(line)
            p.drawLine(QRectF(x, 0, 0, h).topLeft(), QRectF(x, 0, 0, h).bottomLeft())
            return
        top, bottom = tab.y(), tab.y() + tab.height()
        # kifelé ívelő sarkok: a fül háttere a panel felé kiszélesedik
        for corner_y, center_y, start in ((top - FLARE, top - FLARE, 270), (bottom, bottom + FLARE, 0)):
            p.fillRect(QRectF(w - FLARE, corner_y, FLARE, FLARE), QColor(style.BG1))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(style.BG0))
            p.drawEllipse(QRectF(w - 2 * FLARE, center_y - FLARE, 2 * FLARE, 2 * FLARE))
            p.setBrush(Qt.NoBrush)
            p.setPen(line)
            p.drawArc(QRectF(w - 2 * FLARE, center_y - FLARE, 2 * FLARE, 2 * FLARE), start * 16, 90 * 16)
        # a panel szegélye a kiválasztott fülnél megszakad
        p.setPen(line)
        p.drawLine(int(x), 0, int(x), top - FLARE)
        p.drawLine(int(x), bottom + FLARE, int(x), h)
