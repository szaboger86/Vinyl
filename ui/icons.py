"""A program ikonja: egy bakelitlemez, rajzolva (nincs hozzá külön képfájl)."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

from ui import style


def app_icon() -> QIcon:
    size = 256
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = size / 2
    # a lemez
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#0e0f13"))
    p.drawEllipse(int(c - 120), int(c - 120), 240, 240)
    # barázdák
    for r in (108, 94, 80, 66):
        p.setPen(QPen(QColor(255, 255, 255, 26), 2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(int(c - r), int(c - r), 2 * r, 2 * r)
    # fényes csík a lemez peremén
    p.setPen(QPen(QColor(255, 255, 255, 60), 5, Qt.SolidLine, Qt.RoundCap))
    p.drawArc(int(c - 116), int(c - 116), 232, 232, 40 * 16, 50 * 16)
    # a címke és a lyuk
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(style.ACCENT))
    p.drawEllipse(int(c - 42), int(c - 42), 84, 84)
    p.setBrush(QColor("#0e0f13"))
    p.drawEllipse(int(c - 9), int(c - 9), 18, 18)
    p.end()
    return QIcon(pm)
