"""Vízszintes kapcsoló (toggle switch) a be/ki beállításokhoz, a jelölőnégyzet helyett.

QCheckBox-leszármazott, így ugyanúgy használható: isChecked(), setChecked(), toggled.
Saját maga rajzolja: kikapcsolva szürke sáv, bekapcsolva a téma kiemelőszíne; a gomb
rövid animációval csúszik át. Szóközzel is kapcsolható; letiltva halvány.

A hozzá tartozó feliratok (link_labels) kattintásra kapcsolják, és vele együtt halványulnak.
"""

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QLabel

from ui import style

TRACK_W, TRACK_H = 38, 20
KNOB_MARGIN = 3
ANIM_MS = 140


class ToggleSwitch(QCheckBox):
    def __init__(self, parent=None, checked: bool = False, two_way: bool = False) -> None:
        """two_way: két egyenrangú lehetőség közti választás (pl. Sötét / Világos), nem be/ki –
        ilyenkor a sáv mindkét állásban kiemelőszínű."""
        super().__init__(parent)
        self._two_way = two_way
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._pos = 1.0 if checked else 0.0  # a gomb helye: 0 = bal (ki), 1 = jobb (be)
        self._labels: list[QLabel] = []
        self._kbd_focus = False  # fókuszgyűrű csak billentyűzetes (Tab) fókusznál
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(ANIM_MS)
        self._anim.setEasingCurve(QEasingCurve.InOutCubic)
        super().setChecked(checked)
        self.toggled.connect(self._animate)

    # ---------- a gomb helye (animálható tulajdonság) ----------
    def _get_knob(self) -> float:
        return self._pos

    def _set_knob(self, value: float) -> None:
        self._pos = value
        self.update()

    knob = Property(float, _get_knob, _set_knob)

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        """Programból állítva nincs animáció (pl. a mentett érték betöltésekor)."""
        super().setChecked(checked)
        self._anim.stop()
        self._pos = 1.0 if checked else 0.0
        self.update()

    def _animate(self, checked: bool) -> None:
        if not self.isVisible():
            self._set_knob(1.0 if checked else 0.0)
            return
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    # ---------- feliratok ----------
    def link_labels(self, *labels: QLabel) -> None:
        """A feliratra kattintás is kapcsol; letiltáskor a felirat is halványul."""
        for label in labels:
            self._labels.append(label)
            label.setEnabled(self.isEnabled())
            label.mousePressEvent = self._label_clicked

    def _label_clicked(self, event) -> None:
        if self.isEnabled() and event.button() == Qt.LeftButton:
            self.toggle()
            self.setFocus(Qt.MouseFocusReason)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == event.Type.EnabledChange:
            for label in self._labels:
                label.setEnabled(self.isEnabled())

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        super().focusInEvent(event)

    # ---------- méret, kattintás, rajzolás ----------
    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(TRACK_W + 4, TRACK_H + 4)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        track = QRectF(2, (self.height() - TRACK_H) / 2, TRACK_W, TRACK_H)
        radius = TRACK_H / 2
        on = QColor(style.ACCENT)
        off = on if self._two_way else QColor(style.BORDER)
        # a sáv színe a gomb helyével együtt úszik át
        t = self._pos
        color = QColor(int(off.red() + (on.red() - off.red()) * t),
                       int(off.green() + (on.green() - off.green()) * t),
                       int(off.blue() + (on.blue() - off.blue()) * t))
        if not self.isEnabled():
            color.setAlphaF(0.35)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(track, radius, radius)
        if self.hasFocus() and self._kbd_focus:
            ring = QColor(style.ACCENT)
            ring.setAlphaF(0.5)
            p.setPen(QPen(ring, 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(track.adjusted(-1.5, -1.5, 1.5, 1.5), radius + 1.5, radius + 1.5)
        d = TRACK_H - 2 * KNOB_MARGIN
        x = track.left() + KNOB_MARGIN + (TRACK_W - 2 * KNOB_MARGIN - d) * self._pos
        knob = QColor("#ffffff") if self.isEnabled() else QColor(style.TEXT2)
        p.setPen(Qt.NoPen)
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, track.top() + KNOB_MARGIN, d, d))
        p.end()
