"""Vizualizáció: a lejátszósáv fölötti sáv, és a belőle nyíló, többféle nézetű lebegő ablak.

A modul nem importálja a numpy-t: az adatot a `VizSource` hozza a hangelemzőtől, ez csak
rajzol. Így numpy nélkül is betölthető (csak nincs mit mutatnia).
"""

import math

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ui import style

FPS = 30
KINDS = (
    ("bars", "Oszlopok"),
    ("spectrum", "Spektrum"),
    ("wave", "Hullámforma"),
    ("scope", "Oszcilloszkóp"),
)


def fmt_clock(seconds: float) -> str:
    seconds = max(int(seconds), 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


# ---------------------------------------------------------------- adatforrás
class VizSource:
    """Összeköti a rajzolókat a lejátszóval és a hangelemzővel."""

    def __init__(self, player, analyzer) -> None:
        self.player = player
        self.analyzer = analyzer
        self.message = ""  # ha nem tud működni, ez áll a kijelzőn

    @property
    def playing(self) -> bool:
        return bool(self.analyzer and self.player and self.player.is_playing)

    def position(self) -> float | None:
        return self.player.position() if self.player else None

    def duration(self) -> float:
        return self.player.duration() if self.player else 0.0

    def bars(self, n: int):
        pos = self.position() if self.playing else None
        return self.analyzer.frame(pos, n) if pos is not None else None

    def wave(self, n: int):
        pos = self.position() if self.playing else None
        return self.analyzer.wave(pos, n) if pos is not None else None

    def overview(self, bins: int):
        if not (self.analyzer and self.player):
            return None
        return self.analyzer.overview(bins, self.duration())

    def seek(self, seconds: float) -> None:
        if self.player:
            self.player.seek(seconds)


# ---------------------------------------------------------------- oszlopok simítása
class BarState:
    """Oszlopmagasságok: automatikus erősítés, felfutás/lecsengés és eső csúcsjelzők.

    Az automatikus erősítés (AGC) a halk számot is jól látható magasságra emeli, a hangosat
    pedig nem engedi folyton a plafonra ütközni.
    """

    def __init__(self) -> None:
        self.levels: list[float] = []
        self.peaks: list[float] = []
        self._hold: list[int] = []
        self.ref = 0.5  # a közelmúlt legmagasabb értéke (lassan csökken)

    def update(self, target, n: int) -> bool:
        """Egy képkocka: igaz, ha még mozog valami (különben leállhat az időzítő)."""
        if len(self.levels) != n:
            self.levels, self.peaks, self._hold = [0.0] * n, [0.0] * n, [0] * n
        goal = None
        if target is not None and n:
            t = [float(v) for v in target]
            # 3 pontos simítás a frekvencia mentén, hogy ne legyen tüskés
            sm = [t[max(i - 1, 0)] * 0.25 + t[i] * 0.5 + t[min(i + 1, n - 1)] * 0.25
                  for i in range(n)]
            self.ref = max(max(sm), self.ref * 0.993)
            gain = min(max(0.9 / max(self.ref, 0.2), 0.7), 2.2)
            goal = [min(v * gain, 1.0) for v in sm]
        moving = goal is not None
        for i in range(n):
            g = goal[i] if goal is not None else 0.0
            cur = self.levels[i]
            cur += (g - cur) * (0.6 if g > cur else 0.14)  # gyors felfutás, lassú lecsengés
            if cur < 0.004:
                cur = 0.0
            self.levels[i] = cur
            if cur >= self.peaks[i]:
                self.peaks[i], self._hold[i] = cur, 14
            elif self._hold[i] > 0:
                self._hold[i] -= 1
            else:
                self.peaks[i] = max(cur, self.peaks[i] - 0.015)
            if cur > 0 or self.peaks[i] > 0.004:
                moving = True
        return moving


def _bar_brush(rect: QRectF) -> QBrush:
    grad = QLinearGradient(rect.left(), rect.bottom(), rect.left(), rect.top())
    grad.setColorAt(0.0, QColor(style.ACCENT_DIM))
    grad.setColorAt(0.55, QColor(style.ACCENT))
    grad.setColorAt(1.0, QColor(style.ACCENT).lighter(140))
    return QBrush(grad)


def draw_bars(p: QPainter, rect: QRectF, state: BarState, bar_w: float, gap: float) -> None:
    """Oszlopok csúcsjelzővel. A szín a magassággal változik (alul sötétebb, fent világosabb)."""
    brush = _bar_brush(rect)
    cap = QColor(style.ACCENT).lighter(150)
    idle = QColor(style.ACCENT_DIM)
    idle.setAlpha(170)
    bottom = rect.bottom()
    for i, lv in enumerate(state.levels):
        x = rect.left() + i * (bar_w + gap)
        if lv < 0.01:
            p.fillRect(QRectF(x, bottom - 4, bar_w, 4), idle)  # csendben halvány, alacsony oszlop
        else:
            bh = max(lv * rect.height(), 2.0)
            p.fillRect(QRectF(x, bottom - bh, bar_w, bh), brush)
        if state.peaks[i] > 0.03:
            p.fillRect(QRectF(x, bottom - state.peaks[i] * rect.height() - 3, bar_w, 2), cap)


# ---------------------------------------------------------------- a lejátszósáv fölötti sáv
class VisualizerBar(QFrame):
    """A kis vizualizáció-sáv. Rákattintva nagy ablakban nyílik meg."""

    clicked = Signal()
    BAR_W, GAP = 4, 3

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("visualizer")
        self.setFixedHeight(48)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Kattints a nagy vizualizációhoz (több típus közül választhatsz)")
        self.provider = None
        self.message = ""
        self.state = BarState()
        self._grace = 0  # indítás után ennyi képkockáig akkor is fut, ha még nincs adat
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // FPS)
        self._timer.timeout.connect(self._tick)

    def _bar_count(self) -> int:
        return max(int((self.width() - 16 + self.GAP) // (self.BAR_W + self.GAP)), 1)

    def start(self) -> None:
        self._grace = FPS * 3  # az ffmpeg-nek és az mpv-nek kell egy kis idő az induláshoz
        if not self._timer.isActive():
            self._timer.start()

    def _tick(self) -> None:
        n = self._bar_count()
        target = self.provider(n) if self.provider else None
        moving = self.state.update(target, n)
        self.update()
        self._grace = max(self._grace - 1, 0)
        if not moving and target is None and not self._grace:
            self._timer.stop()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        if not self.state.levels:  # az első kirajzolás előtt is a halvány sáv látszik
            self.state.update(None, self._bar_count())
        draw_bars(p, QRectF(8, 4, self.width() - 16, self.height() - 8),
                  self.state, self.BAR_W, self.GAP)
        if self.message:
            p.setPen(QColor(style.TEXT1))
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
        p.end()


# ---------------------------------------------------------------- a nagy ablak rajzvászna
class VizCanvas(QWidget):
    """A nagy ablak rajzfelülete: négy megjelenítési típus."""

    def __init__(self, source: VizSource) -> None:
        super().__init__()
        self.source = source
        self.kind = "bars"
        self.state = BarState()
        self._overview = None
        self._scope = None
        self._scope_ref = 0.2
        self._pos = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // FPS)
        self._timer.timeout.connect(self._tick)
        self.setMinimumHeight(160)

    # ---------- vezérlés ----------
    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.state = BarState()
        self._overview = self._scope = None
        self.setCursor(Qt.PointingHandCursor if kind == "wave" else Qt.ArrowCursor)
        self.update()

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def _plot_rect(self) -> QRectF:
        return QRectF(16, 14, self.width() - 32, self.height() - 28)

    def _tick(self) -> None:
        r = self._plot_rect()
        pos = self.source.position() if self.source.playing else None
        if self.kind == "bars":
            n = min(max(int(r.width() // 16), 24), 80)
            self.state.update(self.source.bars(n), n)
        elif self.kind == "spectrum":
            n = min(max(int(r.width() // 3), 64), 400)
            self.state.update(self.source.bars(n), n)
        elif self.kind == "wave":
            self._overview = self.source.overview(min(max(int(r.width() // 3), 40), 1200))
            if pos is not None:
                self._pos = pos
        elif self.kind == "scope":
            self._scope = self.source.wave(1024)
        self.update()

    # ---------- egér: a hullámformán kattintva tekerünk ----------
    def _seek_to(self, x: float) -> None:
        dur = self.source.duration()
        r = self._plot_rect()
        if self.kind == "wave" and dur > 0 and r.width() > 0:
            frac = min(max((x - r.left()) / r.width(), 0.0), 1.0)
            self._pos = frac * dur
            self.source.seek(self._pos)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._seek_to(event.position().x())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if event.buttons() & Qt.LeftButton:
            self._seek_to(event.position().x())

    # ---------- rajzolás ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(style.LINE), 1))
        p.setBrush(QColor(style.BG1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 8, 8)
        r = self._plot_rect()
        if self.source.message:
            p.setPen(QColor(style.TEXT1))
            p.drawText(self.rect(), Qt.AlignCenter, self.source.message)
        elif self.kind == "bars":
            self._paint_bars(p, r)
        elif self.kind == "spectrum":
            self._paint_spectrum(p, r)
        elif self.kind == "wave":
            self._paint_wave(p, r)
        else:
            self._paint_scope(p, r)
        p.end()

    def _paint_bars(self, p: QPainter, r: QRectF) -> None:
        n = len(self.state.levels) or min(max(int(r.width() // 16), 24), 80)
        if not self.state.levels:
            self.state.update(None, n)
        gap = max(2.0, r.width() / n * 0.22)
        bar_w = (r.width() - gap * (n - 1)) / n
        draw_bars(p, r, self.state, bar_w, gap)

    def _paint_spectrum(self, p: QPainter, r: QRectF) -> None:
        lv = self.state.levels
        # vezetővonalak és címkék a logaritmikus frekvenciatengelyen (35 Hz – 16 kHz)
        lo, hi = math.log(35.0), math.log(16000.0)
        p.setFont(self.font())
        for f, label in ((100, "100"), (1000, "1k"), (10000, "10k")):
            x = r.left() + r.width() * (math.log(f) - lo) / (hi - lo)
            p.setPen(QPen(QColor(style.LINE), 1))
            p.drawLine(int(x), int(r.top()), int(x), int(r.bottom()))
            p.setPen(QColor(style.TEXT2))
            p.drawText(int(x) + 4, int(r.bottom()) - 4, label)
        if not lv:
            return
        step = r.width() / max(len(lv) - 1, 1)
        line = QPainterPath()
        for i, v in enumerate(lv):
            pt = (r.left() + i * step, r.bottom() - max(v, 0.012) * r.height())
            line.moveTo(*pt) if i == 0 else line.lineTo(*pt)
        fill = QPainterPath(line)
        fill.lineTo(r.right(), r.bottom())
        fill.lineTo(r.left(), r.bottom())
        fill.closeSubpath()
        grad = QLinearGradient(0, r.bottom(), 0, r.top())
        top = QColor(style.ACCENT)
        top.setAlpha(190)
        bottom = QColor(style.ACCENT_DIM)
        bottom.setAlpha(25)
        grad.setColorAt(0, bottom)
        grad.setColorAt(1, top)
        p.fillPath(fill, QBrush(grad))
        p.setPen(QPen(QColor(style.ACCENT).lighter(135), 2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(line)

    def _paint_wave(self, p: QPainter, r: QRectF) -> None:
        mid = r.center().y()
        ov = self._overview
        dur = self.source.duration()
        if not ov or dur <= 0:
            p.setPen(QPen(QColor(style.LINE), 2))
            p.drawLine(int(r.left()), int(mid), int(r.right()), int(mid))
            return
        lo, hi, ready = ov
        n = len(lo)
        step = r.width() / n
        play_x = r.left() + r.width() * min(self._pos / dur, 1.0)
        played, rest, loading = QColor(style.ACCENT), QColor(style.ACCENT_DIM), QColor(style.LINE)
        half = r.height() / 2 - 14
        for i in range(n):
            x = r.left() + i * step
            if i >= ready:  # még nincs kibontva
                p.fillRect(QRectF(x, mid - 1, max(step - 1, 1), 2), loading)
                continue
            top, bot = mid - hi[i] * half, mid - lo[i] * half
            color = played if x + step <= play_x else rest
            p.fillRect(QRectF(x, top, max(step - 1, 1), max(bot - top, 1.5)), color)
        p.setPen(QPen(QColor(style.TEXT0), 2))
        p.drawLine(int(play_x), int(r.top()), int(play_x), int(r.bottom() - 14))
        p.setPen(QColor(style.TEXT2))
        p.drawText(int(r.left()), int(r.bottom()), fmt_clock(self._pos))
        p.drawText(QRectF(r.left(), r.bottom() - 14, r.width(), 16),
                   Qt.AlignRight | Qt.AlignVCenter, fmt_clock(dur))

    def _paint_scope(self, p: QPainter, r: QRectF) -> None:
        mid = r.center().y()
        p.setPen(QPen(QColor(style.LINE), 1))
        p.drawLine(int(r.left()), int(mid), int(r.right()), int(mid))
        w = self._scope
        if w is None or len(w) < 2:
            return
        peak = max(float(max(w)), float(-min(w)))
        self._scope_ref = max(peak, self._scope_ref * 0.97)  # lassan igazodó erősítés
        gain = min(0.9 / max(self._scope_ref, 0.08), 8.0)
        step = r.width() / (len(w) - 1)
        path = QPainterPath()
        for i, v in enumerate(w):
            y = mid - max(min(float(v) * gain, 1.0), -1.0) * (r.height() / 2)
            path.moveTo(r.left(), y) if i == 0 else path.lineTo(r.left() + i * step, y)
        glow = QColor(style.ACCENT)
        glow.setAlpha(45)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(glow, 7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)  # fénylés
        p.setPen(QPen(QColor(style.ACCENT).lighter(140), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)


# ---------------------------------------------------------------- a lebegő ablak
class VisualizerWindow(QWidget):
    """Önálló, átméretezhető ablak, a típus (oszlopok, spektrum…) választható."""

    def __init__(self, source: VizSource, settings, parent=None) -> None:
        super().__init__(parent, Qt.Window)
        self._settings = settings
        self.setWindowTitle("Vinyl – Vizualizáció")
        self.setMinimumSize(420, 260)
        self.resize(860, 440)

        self.canvas = VizCanvas(source)
        kind = settings.value("viz/kind", "bars")
        if kind not in dict(KINDS):
            kind = "bars"
        self.canvas.set_kind(kind)

        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, label in KINDS:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == kind)
            b.clicked.connect(lambda _c=False, k=key: self._set_kind(k))
            group.addButton(b)
            row.addWidget(b)
        row.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        lay.addLayout(row)
        lay.addWidget(self.canvas, 1)

        geometry = settings.value("viz/geometry")
        if geometry:
            self.restoreGeometry(geometry)

    def _set_kind(self, key: str) -> None:
        self.canvas.set_kind(key)
        self._settings.setValue("viz/kind", key)

    def showEvent(self, event) -> None:  # noqa: N802
        self.canvas.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self.canvas.stop()
        self._settings.setValue("viz/geometry", self.saveGeometry())
        super().hideEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)
