"""Vizualizáció.

* A lejátszósáv fölötti sáv: bal kattintásra vált a típusok között (oszlopok, spektrum,
  hullámforma, oszcilloszkóp), jobb kattintásra megnyílik a Winamp-szerű ablak.
* A Winamp-szerű látvány: visszacsatolásos (MilkDrop-féle). Egyelőre egy van, de a
  `WINAMP_PRESETS` listába újak is vehetők. Ugyanaz a rajzvászon (`WinampCanvas`) vagy önálló,
  átméretezhető ablakban fut, vagy a bal oldali lista aljára dokkolva – a főablak költözteti.

A modul nem importálja a numpy-t: az adatot a `VizSource` hozza a hangelemzőtől, ez csak
rajzol. Így numpy nélkül is betölthető (csak nincs mit mutatnia).
"""

import math
import time

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui import style

FPS = 30
# a sáv típusai, ebben a sorrendben vált a bal kattintás
KINDS = (
    ("bars", "Oszlopok"),
    ("spectrum", "Spektrum"),
    ("wave", "Hullámforma"),
    ("scope", "Oszcilloszkóp"),
)


# ---------------------------------------------------------------- adatforrás
class VizSource:
    """Összeköti a rajzolókat a lejátszóval és a hangelemzővel."""

    def __init__(self, player, analyzer) -> None:
        self.player = player
        self.analyzer = analyzer
        self.message = ""        # ha nem tud működni, ez áll a kijelzőn
        self.on_unavailable = None  # hívás: egyszer, ha az ffmpeg hiányzik
        self._gain = ("", "")
        self._gain_at = 0.0
        self.follow_gain = True   # a sávok követik az erősítést (hangerő, Equalizer)
        self._curve_key = None
        self._curve: list = []

    def _check(self) -> None:
        if self.analyzer and not self.analyzer.available and not self.message:
            self.message = "nem található az ffmpeg (sudo apt install ffmpeg)"
            if self.on_unavailable:
                self.on_unavailable(self.message)

    @property
    def playing(self) -> bool:
        # élő adást az elemző nem tud külön dekódolni: ne a korábbi szám sávjait mutassa
        return bool(self.analyzer and self.player and self.player.is_playing and not self.player.is_live)

    def gain_readout(self) -> tuple[str, str]:
        """(rövid felirat, részletes tooltip) az aktuális erősítésről; negyedmásodpercenként frissül."""
        now = time.monotonic()
        if now - self._gain_at < 0.25:
            return self._gain
        self._gain_at = now
        if not self.player:
            self._gain = ("", "")
            return self._gain
        g = self.player.gain_info()
        out = self.player.output_info()

        def fmt(db: float) -> str:
            if abs(db) < 0.05:
                return "0,0 dB"
            return f"{db:+.1f}".replace("-", "−").replace(".", ",") + " dB"
        parts = []
        if not out.get("volume_control", True):
            text = "BITSTREAM"
            tip = ("Nyers bitstream (passthrough): a hangerőt a soundbar szabályozza, a program "
                   "nem tud erősítést alkalmazni.")
        else:
            text = "MUTE" if g["total_db"] is None else fmt(g["total_db"])
            parts.append(f"Hangerő (csúszka, korláttal): {fmt(g['volume_db'])}"
                         if g["volume_db"] != float("-inf") else "Hangerő: némítva")
            if g["eq_bands"]:
                parts.append(f"Equalizer előerősítő: {fmt(g['eq_preamp_db'])}")
            if g["norm"] in ("track", "album"):
                parts.append(f"ReplayGain ({'szám' if g['norm'] == 'track' else 'album'}): {fmt(g['rg_db'])}")
                text += "  RG"
            elif g["norm"] == "auto":
                parts.append(f"Automatikus hangosságkiegyenlítés: cél {g['target']:g} LUFS "
                             "(a szűrő erősítése menet közben változik, itt nem látszik)")
                text += "  AUTO"
            if g["system_db"] is not None:
                parts.append(f"Rendszerhangerő (soundbar, {g['system_pct']}%): {fmt(g['system_db'])}")
                text += "  SYS"
            tip = ("Alkalmazott erősítés (a 0 dB a teljes kivezérlés)\n" + "\n".join(parts)
               + "\n\nA sávok csak az Equalizer erősítését mutatják; piros fej: az EQ túlvezérel.")
        self._gain = (text, tip)
        return self._gain

    def refresh_gain(self) -> None:
        """Hangerő-változás után: a következő rajzolás friss értéket olvasson."""
        self._gain_at = 0.0

    def gain_text(self) -> str:
        return self.gain_readout()[0]

    def position(self) -> float | None:
        return self.player.position() if self.player else None

    def duration(self) -> float:
        return self.player.duration() if self.player else 0.0

    def bars(self, n: int):
        """A felvétel saját spektruma (az EQ-t a megjelenítő az AGC után rakja rá, lásd BarState)."""
        self._check()
        pos = self.position() if self.playing else None
        return self.analyzer.frame(pos, n) if pos is not None else None

    def bars_eq(self, n: int):
        """Mint a `bars`, de az Equalizer erősítésével együtt (az AGC nélküli megjelenítőknek)."""
        lv = self.bars(n)
        if lv is None or not self.follow_gain:
            return lv
        return (lv + self.eq_delta(n)).clip(0.0, 1.0)

    def wave(self, n: int):
        pos = self.position() if self.playing else None
        wv = self.analyzer.wave(pos, n) if pos is not None else None
        if wv is None or not self.follow_gain or not self.player:
            return wv
        g = self.player.gain_info()
        if not g["eq_bands"]:
            return wv
        # az EQ összhatása a jelszintre: közelítés az előerősítő és a sávok átlaga alapján
        db = g["eq_preamp_db"] + sum(x for _f, x in g["eq_bands"]) / len(g["eq_bands"])
        return (wv * 10 ** (db / 20)).clip(-1.0, 1.0)

    def eq_delta(self, n: int) -> list[float]:
        """Oszloponkénti szintváltozás (a 0..1 skálán): CSAK az Equalizer (előerősítő + sávok).

        A hangerőszabályzó szándékosan nincs benne: a sávoknak az EQ erősítését kell mutatniuk,
        hogy látsszon, ha túlvezérlik a jelet (torzítás). Az EQ-sávok csúcsszűrők (1 oktáv
        széles): a hatásuk 1 / (1 + (Δoktáv / 0,5)²) szerint csökken a középfrekvenciától."""
        if not (self.follow_gain and self.player and self.analyzer):
            return [0.0] * n
        g = self.player.gain_info()
        key = (n, g["eq_preamp_db"], tuple(g["eq_bands"]))
        if key == self._curve_key:
            return self._curve
        a = self.analyzer
        edges = [a.min_freq * (a.max_freq / a.min_freq) ** (i / n) for i in range(n + 1)]
        out = []
        for i in range(n):
            f = (edges[i] * edges[i + 1]) ** 0.5
            db = g["eq_preamp_db"]
            for fc, gain in g["eq_bands"]:
                if gain:
                    db += gain / (1 + (math.log2(f / fc) / 0.5) ** 2)
            out.append(db / EQ_VIZ_RANGE)
        self._curve_key, self._curve = key, out
        return out

    def overview(self, bins: int):
        if not (self.analyzer and self.player):
            return None
        return self.analyzer.overview(bins, self.duration())


def draw_gain(p: QPainter, rect, source: "VizSource", align=Qt.AlignRight | Qt.AlignTop) -> None:
    """Az alkalmazott erősítés kis kijelzője a sarokban (sötét árnyékkal, hogy a látványon is olvasható)."""
    text = source.gain_text()
    if not text:
        return
    font = p.font()
    font.setPointSize(8)
    font.setBold(True)
    p.setFont(font)
    r = rect.adjusted(8, 4, -10, -4)
    p.setPen(QColor(0, 0, 0, 200))
    p.drawText(r.translated(1, 1), align, text)
    p.setPen(QColor("#ffffff"))
    p.drawText(r, align, text)


# az EQ-erősítés kijelzése: ennyi dB felel meg a sáv teljes magasságának (kisebb = érzékenyebb);
# a 62 dB-es spektrumskálán a ±12 dB csak a magasság ötöde lett volna, alig látszott
EQ_VIZ_RANGE = 36.0

CLIP_RED = QColor("#ff3b30")  # az EQ által túlvezérelt (torzító) oszlop jelzése


# ---------------------------------------------------------------- oszlopok simítása
class BarState:
    """Oszlopmagasságok: automatikus erősítés, felfutás/lecsengés és eső csúcsjelzők.

    Az automatikus erősítés (AGC) a halk számot is jól látható magasságra emeli, a hangosat
    pedig nem engedi folyton a plafonra ütközni.
    """

    def __init__(self) -> None:
        self.levels: list[float] = []
        self.peaks: list[float] = []
        self.clip: list[bool] = []   # az Equalizer a plafonon túlvezérelte az oszlopot (torzítás)
        self._hold: list[int] = []
        self.ref = 0.5  # a közelmúlt legmagasabb értéke (lassan csökken)

    def update(self, target, n: int, delta=None) -> bool:
        """Egy képkocka: igaz, ha még mozog valami (különben leállhat az időzítő)."""
        if len(self.levels) != n:
            self.levels, self.peaks, self._hold = [0.0] * n, [0.0] * n, [0] * n
            self.clip = [False] * n
        goal = None
        if target is not None and n:
            t = [float(v) for v in target]
            # 3 pontos simítás a frekvencia mentén, hogy ne legyen tüskés
            sm = [t[max(i - 1, 0)] * 0.25 + t[i] * 0.5 + t[min(i + 1, n - 1)] * 0.25
                  for i in range(n)]
            self.ref = max(max(sm), self.ref * 0.993)
            gain = min(max(0.9 / max(self.ref, 0.2), 0.7), 2.2)
            raw = [v * gain + (delta[i] if delta else 0.0) for i, v in enumerate(sm)]
            goal = [min(max(v, 0.0), 1.0) for v in raw]
            # az EQ emelése (delta > 0) a plafonon túl: torzítás
            self.clip = [bool(delta) and delta[i] > 0.01 and raw[i] > 1.0 for i in range(n)]
        if goal is None:
            self.clip = [False] * n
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


# ---------------------------------------------------------------- a sáv rajzolója
class StripRenderer:
    """A sáv négy típusa. A `rect` a rajzterület, ezért tetszőleges méretben használható."""

    BAR_W, GAP = 4, 3

    def __init__(self) -> None:
        self.kind = "bars"
        self.state = BarState()
        self.overview = None
        self.scope = None
        self.scope_ref = 0.2
        self.pos = 0.0

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.state = BarState()
        self.overview = self.scope = None

    # ---------- adat ----------
    def _n(self, r: QRectF) -> int:
        if self.kind == "bars":
            return max(int((r.width() + self.GAP) // (self.BAR_W + self.GAP)), 1)
        return min(max(int(r.width() // 3), 64), 400)

    def tick(self, source: VizSource, r: QRectF) -> bool:
        """Új adat a kirajzoláshoz. Igaz, ha még mozog valami (különben leállhat az időzítő)."""
        playing = source.playing
        if self.kind in ("bars", "spectrum"):
            n = self._n(r)
            return self.state.update(source.bars(n), n, source.eq_delta(n))
        if self.kind == "wave":
            self.overview = source.overview(min(max(int(r.width() // 3), 40), 1200))
            if playing:
                self.pos = source.position() or 0.0
            return playing
        self.scope = source.wave(1024)
        return self.scope is not None

    # ---------- rajz ----------
    def paint(self, p: QPainter, r: QRectF, source: VizSource) -> None:
        if self.kind == "bars":
            self._bars(p, r)
        elif self.kind == "spectrum":
            self._spectrum(p, r)
        elif self.kind == "wave":
            self._wave(p, r, source.duration())
        else:
            self._scope(p, r)

    def _baseline(self, p: QPainter, r: QRectF) -> None:
        idle = QColor(style.VIZ_LOW)
        idle.setAlpha(170)
        p.fillRect(QRectF(r.left(), r.bottom() - 2, r.width(), 2), idle)

    def _bars(self, p: QPainter, r: QRectF) -> None:
        n = self._n(r)
        if len(self.state.levels) != n:
            self.state.update(None, n)
        grad = QLinearGradient(r.left(), r.bottom(), r.left(), r.top())
        grad.setColorAt(0.0, QColor(style.VIZ_LOW))
        grad.setColorAt(0.55, QColor(style.ACCENT))
        grad.setColorAt(1.0, QColor(style.VIZ_HIGH))
        brush = QBrush(grad)
        cap = QColor(style.VIZ_HIGH)
        idle = QColor(style.VIZ_LOW)
        idle.setAlpha(170)
        for i, lv in enumerate(self.state.levels):
            x = r.left() + i * (self.BAR_W + self.GAP)
            if lv < 0.01:  # csendben halvány, alacsony oszlop
                p.fillRect(QRectF(x, r.bottom() - 4, self.BAR_W, 4), idle)
            else:
                bh = max(lv * r.height(), 2.0)
                p.fillRect(QRectF(x, r.bottom() - bh, self.BAR_W, bh), brush)
            if self.state.clip and self.state.clip[i]:  # torzítás: piros fej az oszlopon
                p.fillRect(QRectF(x, r.top(), self.BAR_W, 5), CLIP_RED)
            elif self.state.peaks[i] > 0.03:  # eső csúcsjelző
                p.fillRect(QRectF(x, r.bottom() - self.state.peaks[i] * r.height() - 3,
                                  self.BAR_W, 2), cap)

    def _spectrum(self, p: QPainter, r: QRectF) -> None:
        lv = self.state.levels
        if not lv or max(lv) < 0.01:
            self._baseline(p, r)
            return
        step = r.width() / max(len(lv) - 1, 1)
        line = QPainterPath()
        for i, v in enumerate(lv):
            x, y = r.left() + i * step, r.bottom() - max(v, 0.02) * r.height()
            line.moveTo(x, y) if i == 0 else line.lineTo(x, y)
        fill = QPainterPath(line)
        fill.lineTo(r.right(), r.bottom())
        fill.lineTo(r.left(), r.bottom())
        fill.closeSubpath()
        grad = QLinearGradient(0, r.bottom(), 0, r.top())
        top, bottom = QColor(style.ACCENT), QColor(style.VIZ_LOW)
        top.setAlpha(190)
        bottom.setAlpha(30)
        grad.setColorAt(0, bottom)
        grad.setColorAt(1, top)
        p.fillPath(fill, QBrush(grad))
        p.setPen(QPen(QColor(style.VIZ_HIGH), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawPath(line)

    def _wave(self, p: QPainter, r: QRectF, dur: float) -> None:
        ov = self.overview
        mid = r.center().y()
        if not ov or dur <= 0:
            self._baseline(p, r)
            return
        lo, hi, ready = ov
        n = len(lo)
        step = r.width() / n
        play_x = r.left() + r.width() * min(self.pos / dur, 1.0)
        played, rest, loading = QColor(style.ACCENT), QColor(style.VIZ_LOW), QColor(style.LINE)
        half = r.height() / 2 - 1
        for i in range(n):
            x = r.left() + i * step
            if i >= ready:  # még nincs kibontva
                p.fillRect(QRectF(x, mid - 0.5, max(step - 1, 1), 1), loading)
                continue
            top, bot = mid - hi[i] * half, mid - lo[i] * half
            p.fillRect(QRectF(x, top, max(step - 1, 1), max(bot - top, 1.0)),
                       played if x + step <= play_x else rest)
        p.setPen(QPen(QColor(style.TEXT0), 1.5))
        p.drawLine(int(play_x), int(r.top()), int(play_x), int(r.bottom()))

    def _scope(self, p: QPainter, r: QRectF) -> None:
        mid = r.center().y()
        w = self.scope
        if w is None or len(w) < 2:
            p.setPen(QPen(QColor(style.VIZ_LOW), 1.5))
            p.drawLine(int(r.left()), int(mid), int(r.right()), int(mid))
            return
        peak = max(float(max(w)), float(-min(w)))
        self.scope_ref = max(peak, self.scope_ref * 0.97)  # lassan igazodó erősítés
        gain = min(0.9 / max(self.scope_ref, 0.08), 8.0)
        step = r.width() / (len(w) - 1)
        path = QPainterPath()
        for i, v in enumerate(w):
            y = mid - max(min(float(v) * gain, 1.0), -1.0) * (r.height() / 2)
            path.moveTo(r.left(), y) if i == 0 else path.lineTo(r.left() + i * step, y)
        glow = QColor(style.ACCENT)
        glow.setAlpha(45)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(glow, 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)  # fénylés
        p.setPen(QPen(QColor(style.VIZ_HIGH), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)


# ---------------------------------------------------------------- a lejátszósáv fölötti sáv
class VisualizerBar(QFrame):
    """A kis vizualizáció-sáv.

    Bal kattintás: vált a típusok között. Jobb kattintás: `winamp_requested` jel.
    """

    winamp_requested = Signal()

    def __init__(self, settings, source: VizSource) -> None:
        super().__init__()
        self.setObjectName("visualizer")
        self.setFixedHeight(48)
        self.setCursor(Qt.PointingHandCursor)
        self._base_tip = ("Bal kattintás: váltás a típusok között\n"
                          "Jobb kattintás: Winamp-szerű vizualizáció külön ablakban")
        self._gain_tip = ""
        self._live = False  # rádió van a lejátszósávon
        self._update_tip()
        self._settings = settings
        self.source = source
        self.message = ""
        self.renderer = StripRenderer()
        kind = settings.value("viz/kind", "bars")
        self.renderer.set_kind(kind if kind in dict(KINDS) else "bars")
        self._label_until = 0.0  # a típus neve ennyi ideig látszik váltás után
        self._grace = 0          # indítás után ennyi képkockáig akkor is fut, ha még nincs adat
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // FPS)
        self._timer.timeout.connect(self._tick)

    def _rect(self) -> QRectF:
        return QRectF(8, 5, self.width() - 16, self.height() - 10)

    def set_live(self, live: bool) -> None:
        """Rádió módban a tooltip megmondja, miért üres a sáv."""
        self._live = live
        self._update_tip()

    def _update_tip(self) -> None:
        live = "Online rádiónál a vizualizáció nem érhető el, csak saját zenénél működik." if self._live else ""
        self.setToolTip("\n\n".join(filter(None, (live, self._base_tip, self._gain_tip))))

    def start(self) -> None:
        if self.isHidden():
            return  # kikapcsolt sáv: ne számoljon feleslegesen
        self._grace = FPS * 3  # az ffmpeg-nek és az mpv-nek kell egy kis idő az induláshoz
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        self.start()  # visszakapcsoláskor azonnal éledjen újra (magától leáll, ha nincs mozgás)
        super().showEvent(event)

    def _tick(self) -> None:
        moving = self.renderer.tick(self.source, self._rect())
        self.update()
        self._grace = max(self._grace - 1, 0)
        if not moving and not self._grace:
            self._timer.stop()

    def next_kind(self) -> None:
        keys = [k for k, _ in KINDS]
        nxt = keys[(keys.index(self.renderer.kind) + 1) % len(keys)]
        self.renderer.set_kind(nxt)
        self._settings.setValue("viz/kind", nxt)
        self._label_until = time.monotonic() + 1.4  # röviden kiírjuk, mire váltottunk
        QTimer.singleShot(1500, self.update)
        self._tick()  # azonnal rajzolja az új típust, akkor is, ha épp nem szól semmi

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.next_kind()
        elif event.button() == Qt.RightButton:
            self.winamp_requested.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self.renderer.paint(p, self._rect(), self.source)
        p.setRenderHint(QPainter.Antialiasing, False)
        if self.message:
            p.setPen(QColor(style.TEXT1))
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
        elif time.monotonic() < self._label_until:
            p.setPen(QColor(style.TEXT1))
            p.drawText(14, 16, dict(KINDS)[self.renderer.kind])
        if not self.message:
            draw_gain(p, self.rect(), self.source)
            tip = self.source.gain_readout()[1]
            if tip != self._gain_tip:
                self._gain_tip = tip
                self._update_tip()
        p.end()


# ---------------------------------------------------------------- Winamp-szerű látvány
class SwirlPreset:
    """„Örvény”: visszacsatolásos látvány (MilkDrop-féle). Minden képkocka az előző elforgatott,
    nagyított, elhalványított másolatára rajzol, ettől lesz a nyomvonalas, alagút-szerű hatás.
    A hullámforma gyűrűként, a spektrum sugarakként jelenik meg, az ütemre pedig felvillan."""

    name = "Örvény"

    def __init__(self) -> None:
        self.img: QImage | None = None
        self._tmp: QImage | None = None
        self.hue = 0.0
        self.t = 0.0
        self.dir = 1
        self.bass_avg = 0.15
        self.kick = 0.0
        self.wave_ref = 0.2

    def step(self, source: VizSource, w: int, h: int) -> None:
        if self.img is None or (self.img.width(), self.img.height()) != (w, h):
            self.img = QImage(w, h, QImage.Format_RGB32)
            self.img.fill(QColor(5, 6, 10))
            self._tmp = QImage(w, h, QImage.Format_RGB32)

        bars = source.bars_eq(32)
        wave = source.wave(512)
        live = bars is not None
        b = [float(v) for v in bars] if live else [0.0] * 32
        bass = sum(b[:4]) / 4
        mid = sum(b[4:14]) / 10
        treble = sum(b[14:]) / 18

        # ütemérzékelés: a mély hang hirtelen kiugrik az átlagához képest
        if live and bass > 0.28 and bass > self.bass_avg * 1.3 and self.kick < 0.5:
            self.kick = 1.0
            self.hue += 0.07
            self.dir = -self.dir
        self.bass_avg = self.bass_avg * 0.94 + bass * 0.06
        self.kick *= 0.82
        self.hue = (self.hue + 0.003 + 0.012 * mid) % 1.0
        self.t += 0.03

        rot = self.dir * (0.4 + 2.2 * treble)           # fok / képkocka
        zoom = 1.012 + 0.03 * bass + 0.05 * self.kick
        fade = 0.905 if live else 0.84
        cx, cy = w / 2, h / 2

        p = QPainter(self._tmp)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(0, 0, w, h, QColor(5, 6, 10))
        p.setOpacity(fade)
        p.translate(cx, cy)
        p.rotate(rot)
        p.scale(zoom, zoom)
        p.translate(-cx, -cy)
        p.drawImage(0, 0, self.img)
        p.resetTransform()
        p.setOpacity(1.0)

        if live:
            p.setCompositionMode(QPainter.CompositionMode_Plus)  # a fények összeadódnak
            p.setRenderHint(QPainter.Antialiasing)
            radius = min(w, h) * 0.17 * (1 + 0.35 * bass + 0.5 * self.kick)
            # sugarak: a spektrum
            for k in range(32):
                ang = 2 * math.pi * k / 32 + self.t * 0.4
                length = b[k] * radius * 1.7
                color = QColor.fromHsvF((self.hue + k / 64) % 1.0, 0.9, 1.0, 0.7)
                p.setPen(QPen(color, max(2.0, w / 200)))
                p.drawLine(int(cx + math.cos(ang) * radius), int(cy + math.sin(ang) * radius),
                           int(cx + math.cos(ang) * (radius + length)),
                           int(cy + math.sin(ang) * (radius + length)))
            # gyűrű: a hullámforma
            if wave is not None and len(wave) > 8:
                peak = max(float(max(wave)), float(-min(wave)))
                self.wave_ref = max(peak, self.wave_ref * 0.98)
                gain = min(0.9 / max(self.wave_ref, 0.1), 6.0)
                ring = QPainterPath()
                n = len(wave)
                for i in range(n + 1):
                    v = float(wave[i % n]) * gain
                    ang = 2 * math.pi * i / n
                    rr = radius * (1 + 0.55 * max(min(v, 1.0), -1.0))
                    x, y = cx + math.cos(ang) * rr, cy + math.sin(ang) * rr
                    ring.moveTo(x, y) if i == 0 else ring.lineTo(x, y)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor.fromHsvF(self.hue, 0.7, 1.0, 0.9), max(2.0, w / 190)))
                p.drawPath(ring)
            if self.kick > 0.05:  # ütemre felvillanó, kifelé táguló fényes körvonal
                flash = QColor.fromHsvF((self.hue + 0.5) % 1.0, 0.75, 1.0, 0.55 * self.kick)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(flash, max(3.0, w / 90) * self.kick))
                rr = radius * (1.1 + 1.3 * (1.0 - self.kick))
                p.drawEllipse(int(cx - rr), int(cy - rr), int(2 * rr), int(2 * rr))
        p.end()
        self.img, self._tmp = self._tmp, self.img


# Újabb látványok ide vehetők fel: (kulcs, név, osztály). A ←/→ billentyű vált köztük.
WINAMP_PRESETS = (("swirl", SwirlPreset.name, SwirlPreset),)


class WinampCanvas(QWidget):
    """A Winamp-szerű látvány rajzfelülete. Önállóan mozgatható: ablakban vagy dokkolva él."""

    dock_requested = Signal()
    undock_requested = Signal()
    fullscreen_requested = Signal()
    close_requested = Signal()
    double_clicked = Signal()

    def __init__(self, source: VizSource) -> None:
        super().__init__()
        self.source = source
        self.preset = SwirlPreset()
        self.docked = False  # a gazda állítja; ettől függ a helyi menü
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // FPS)
        self._timer.timeout.connect(self._tick)
        self.setMinimumSize(120, 80)

    def set_preset(self, key: str) -> None:
        for k, _name, cls in WINAMP_PRESETS:
            if k == key:
                self.preset = cls()
                self.update()
                return

    # az időzítő csak akkor fut, ha a vászon látszik (ablakban vagy dokkolva)
    def showEvent(self, event) -> None:  # noqa: N802
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        # belső felbontás: a méret fele (gyorsabb, és a puhaság a hatáshoz is illik)
        w, h = max(self.width() // 2, 100), max(self.height() // 2, 60)
        if not self.source.message:
            self.preset.step(self.source, w, h)
        self.update()

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu(self)
        if self.docked:
            menu.addAction("Kiemelés külön ablakba").triggered.connect(self.undock_requested)
        else:
            menu.addAction("Dokkolás a bal oldali lista aljára").triggered.connect(self.dock_requested)
            menu.addAction("Teljes képernyő (F11)").triggered.connect(self.fullscreen_requested)
        menu.addSeparator()
        menu.addAction("Bezárás").triggered.connect(self.close_requested)
        menu.exec(event.globalPos())

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.double_clicked.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(5, 6, 10))
        img = self.preset.img
        if img is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(self.rect(), img)
        if self.source.message or not self.source.playing:
            p.setPen(QColor(style.TEXT2))
            text = self.source.message and f"Vizualizáció nem elérhető: {self.source.message}" \
                or ("Élő adásnál nem érhető el" if self.source.player and self.source.player.is_live
                    else "Indíts el egy számot")
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, text)
        draw_gain(p, self.rect(), self.source)
        tip = self.source.gain_readout()[1]
        if tip != self.toolTip():
            self.setToolTip(tip)
        p.end()


class WinampWindow(QWidget):
    """Önálló, átméretezhető ablak a Winamp-szerű vizualizációnak.

    Dupla kattintás vagy F11: teljes képernyő. Esc: kilép a teljes képernyőből, vagy bezár.
    D: dokkolás a bal oldali lista aljára. ←/→: másik látvány (ha több van).
    """

    def __init__(self, canvas: WinampCanvas, settings, parent=None) -> None:
        super().__init__(parent, Qt.Window)
        self._settings = settings
        self.canvas = canvas
        self.setWindowTitle("Vinyl – Vizualizáció")
        self.setMinimumSize(320, 220)
        self.resize(900, 560)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        # saját fejléc: a rendszer címsorába nem lehet gombot tenni
        self._head = QWidget()
        self._head.setFixedHeight(28)
        hrow = QHBoxLayout(self._head)
        hrow.setContentsMargins(10, 0, 2, 0)
        title = QLabel("VIZUALIZÁCIÓ")
        title.setObjectName("sectionTitle")
        hrow.addWidget(title)
        hrow.addStretch(1)
        dock_btn = QPushButton("⇲ Vissza dokkolás")
        dock_btn.setObjectName("flat")
        dock_btn.setToolTip("Vissza a bal oldali lista aljára (D)")
        dock_btn.clicked.connect(canvas.dock_requested)
        hrow.addWidget(dock_btn)
        self._lay.addWidget(self._head)
        self._keys = [k for k, _n, _c in WINAMP_PRESETS]
        key = settings.value("viz/winamp_preset", self._keys[0])
        self._index = self._keys.index(key) if key in self._keys else 0
        canvas.set_preset(self._keys[self._index])
        geometry = settings.value("viz/winamp_geometry")
        if geometry:
            self.restoreGeometry(geometry)

    def attach_canvas(self) -> None:
        """A vászon ide költözik (dokkolásból kiemeléskor)."""
        self._lay.addWidget(self.canvas, 1)
        self.canvas.show()

    def toggle_fullscreen(self) -> None:
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.WindowStateChange:
            self._head.setVisible(not self.isFullScreen())  # teljes képernyőn nincs fejléc
        super().changeEvent(event)

    def _switch_preset(self, step: int) -> None:
        self._index = (self._index + step) % len(self._keys)
        self.canvas.set_preset(self._keys[self._index])
        self._settings.setValue("viz/winamp_preset", self._keys[self._index])

    def hideEvent(self, event) -> None:  # noqa: N802
        if not self.isFullScreen():
            self._settings.setValue("viz/winamp_geometry", self.saveGeometry())
        super().hideEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key == Qt.Key_Escape:
            self.showNormal() if self.isFullScreen() else self.close()
        elif key == Qt.Key_F11:
            self.toggle_fullscreen()
        elif key == Qt.Key_D:
            self.canvas.dock_requested.emit()
        elif key == Qt.Key_Right and len(self._keys) > 1:
            self._switch_preset(+1)
        elif key == Qt.Key_Left and len(self._keys) > 1:
            self._switch_preset(-1)
        else:
            super().keyPressEvent(event)
