"""A beépített értesítés megjelenései és kis ablaka.

Waylanden a program maga nem tehet ki ablakot a képernyő sarkába, a többi fölé. Az X11-es ablak
viszont igen (Waylanden az XWaylanden át), ezért ez a fájl önálló programként, a Qt xcb
felületével fut. A `ui/notifier.py` indítja, és a bemenetén soronként egy JSON-t küld:

    {"style", "position", "app", "title", "body", "icon", "progress", "timeout",
     "colors": {"bg", "border", "title", "body", "accent"}}

A bemenet lezárásakor kilép. A projekt többi részét szándékosan nem használja. A Beállítások
előnézete is a `paint` függvénnyel rajzol. Új megjelenés: egy rajzoló és egy sor a STYLES-ban.
"""

import json
import sys
from typing import NamedTuple

from PySide6.QtCore import QRectF, QSocketNotifier, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

MARGIN = 16
PANEL = 48  # ennyi helyet hagy a tálcának, ha a mérete nem ismert


# ---------------------------------------------------------------- rajzolás
def _panel(p: QPainter, w: int, h: int, radius: float, c: dict, alpha: int = 255) -> None:
    bg = QColor(c["bg"])
    bg.setAlpha(alpha)
    p.setPen(QPen(QColor(c["border"]), 1))
    p.setBrush(bg)
    p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), radius, radius)


def _cover(p: QPainter, rect: QRectF, radius: float, cover: QPixmap) -> None:
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    p.save()
    p.setClipPath(clip)
    p.drawPixmap(rect, cover, QRectF(cover.rect()))
    p.restore()


def _text(p: QPainter, rect: QRectF, text: str, color, size: int, bold: bool = False) -> None:
    font = p.font()
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(QColor(color))
    line = p.fontMetrics().elidedText(text, Qt.ElideRight, int(rect.width()))
    p.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, line)


def _progress(p: QPainter, rect: QRectF, value: int, back, front) -> None:
    r = rect.height() / 2
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(back))
    p.drawRoundedRect(rect, r, r)
    if value > 0:
        p.setBrush(QColor(front))
        width = max(rect.width() * min(value, 100) / 100, rect.height())
        p.drawRoundedRect(QRectF(rect.x(), rect.y(), width, rect.height()), r, r)


def _card(p: QPainter, w: int, h: int, d: dict, cover: QPixmap) -> None:
    """Kártya: felül címsor, alatta balra a borító, mellette a két sor."""
    c, progress = d["colors"], d.get("progress")
    _panel(p, w, h, 10, c)
    _text(p, QRectF(12, 1, w - 24, 25), d["app"], c["accent"], 12, True)
    p.fillRect(QRectF(1, 26, w - 2, 1), QColor(c["border"]))
    x = 12
    if not cover.isNull():
        _cover(p, QRectF(12, 37, 68, 68), 6, cover)
        x = 92
    top = 39 if progress is not None else 47
    _text(p, QRectF(x, top, w - x - 12, 24), d["title"], c["title"], 15, True)
    _text(p, QRectF(x, top + 24, w - x - 12, 24), d["body"], c["body"], 13)
    if progress is not None:
        _progress(p, QRectF(x, top + 54, w - x - 12, 6), progress, c["border"], c["accent"])


def _poster(p: QPainter, w: int, h: int, d: dict, cover: QPixmap) -> None:
    """Nagy borító: a kép kitölti a négyzetet, a szöveg alul, sötétedő sávon (mindkét témán fehér)."""
    c, progress = d["colors"], d.get("progress")
    _panel(p, w, h, 14, c)
    full = QRectF(1, 1, w - 2, h - 2)
    if not cover.isNull():
        _cover(p, full, 13, cover)
    shade = QLinearGradient(0, h * 0.4, 0, h)
    shade.setColorAt(0, QColor(0, 0, 0, 0))
    shade.setColorAt(0.5, QColor(0, 0, 0, 170))
    shade.setColorAt(1, QColor(0, 0, 0, 225))
    p.setPen(Qt.NoPen)
    p.setBrush(shade)
    p.drawRoundedRect(full, 13, 13)
    shade = QLinearGradient(0, 0, 0, 56)  # a címsor alatt is, hogy világos borítón is olvasható legyen
    shade.setColorAt(0, QColor(0, 0, 0, 200))
    shade.setColorAt(1, QColor(0, 0, 0, 0))
    p.setBrush(shade)
    p.drawRoundedRect(full, 13, 13)
    _text(p, QRectF(16, 6, w - 32, 24), d["app"], "#ffffff", 13, True)
    top = h - (74 if progress is not None else 62)
    _text(p, QRectF(16, top, w - 32, 26), d["title"], "#ffffff", 17, True)
    _text(p, QRectF(16, top + 26, w - 32, 22), d["body"], "#d8d8d8", 13)
    if progress is not None:
        _progress(p, QRectF(16, h - 20, w - 32, 6), progress, "#66ffffff", c["accent"])


def _pill(p: QPainter, w: int, h: int, d: dict, cover: QPixmap) -> None:
    """Keskeny sáv: áttetsző, kerek borítóval és egy kiemelő gyűrűvel."""
    c, progress = d["colors"], d.get("progress")
    _panel(p, w, h, h / 2, c, 225)
    x = 26
    if not cover.isNull():
        size = h - 14
        _cover(p, QRectF(7, 7, size, size), size / 2, cover)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(c["accent"]), 2))
        p.drawEllipse(QRectF(7, 7, size, size))
        x = h + 6
    right = w - 26
    if progress is not None:
        _progress(p, QRectF(right - 120, h / 2 - 3, 120, 6), progress, c["border"], c["accent"])
        right -= 134
    _text(p, QRectF(x, 7, right - x, 16), d["app"], c["accent"], 11, True)
    _text(p, QRectF(x, 23, right - x, 22), d["title"], c["title"], 14, True)
    _text(p, QRectF(x, 44, right - x, 18), d["body"], c["body"], 12)


class Style(NamedTuple):
    name: str
    width: int
    height: int
    draw: object


STYLES = {
    "card": Style("Kártya", 360, 118, _card),
    "poster": Style("Nagy borító", 240, 240, _poster),
    "pill": Style("Keskeny sáv", 440, 72, _pill),
}
DEFAULT_STYLE = "card"
POSITIONS = {"bottom-left": "Bal oldalt alul", "bottom-center": "Középen alul",
             "bottom-right": "Jobb oldalt alul", "top-center": "A képernyő tetején középen"}
DEFAULT_POSITION = "bottom-right"


def paint(p: QPainter, data: dict, cover: QPixmap) -> None:
    st = STYLES[data["style"]]
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    st.draw(p, st.width, st.height, data, cover)


# ---------------------------------------------------------------- az ablak
class Popup(QWidget):
    def __init__(self) -> None:
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.X11BypassWindowManagerHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._data: dict = {}
        self._cover = QPixmap()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_data(self, data: dict) -> None:
        self._data = data
        self._cover = QPixmap(data.get("icon") or "")
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        # az XWayland nem közli a tálca helyét (ilyenkor a teljes képernyő a szabad terület)
        panel = PANEL if area == screen.geometry() else 0
        st = STYLES[data["style"]]
        self.setFixedSize(st.width, st.height)
        vertical, _, side = data["position"].partition("-")
        x = {"left": area.left() + MARGIN, "center": area.center().x() - st.width // 2,
             "right": area.right() - st.width - MARGIN}[side]
        y = area.top() + MARGIN if vertical == "top" else area.bottom() - st.height - MARGIN - panel
        self.move(x, y)
        self.show()
        self.raise_()
        self.update()
        self._timer.start(data.get("timeout", 5000))

    def mousePressEvent(self, _event) -> None:  # noqa: N802
        self.hide()

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self._data:
            p = QPainter(self)
            paint(p, self._data, self._cover)
            p.end()


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    popup = Popup()

    def read() -> None:
        line = sys.stdin.buffer.raw.readline()  # puffer nélkül: a jelző minden sornál újra szól
        if not line:
            app.quit()
            return
        popup.show_data(json.loads(line))

    notifier = QSocketNotifier(sys.stdin.fileno(), QSocketNotifier.Read)
    notifier.activated.connect(read)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
