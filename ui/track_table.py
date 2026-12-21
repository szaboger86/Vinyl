"""A középső számlista táblázatos formában: sorszám · cím · (hangsávok / formátum) · idő.

A `TrackList` egy közönséges QListWidget (a húzás, kijelölés, `item(i)`, `currentRow()` stb.
változatlanul működik); a sorokat egy delegate rajzolja oszlopokba, a fejléc a lista tetején ül.
Az MKA fájlok hosszú nevénél a cím középen rövidül (az eleje és a vége is látszik), és a fájlnév
végén álló zárójeles kodek-leírás („(DTS 5.1 24-48, FLAC 2.0 16-44)”) külön oszlopba kerül.
"""

import os
import re

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QWidget

from ui import style

ROLE_NO, ROLE_TITLE, ROLE_EXTRA, ROLE_TIME, ROLE_TRACKS, ROLE_ACTIVE, ROLE_FMT, ROLE_MISSING = (
    Qt.UserRole + 10 + i for i in range(8))
MISSING_TEXT = "Eltűnt"
MISSING_OPACITY = 0.4  # az eltűnt szám sora ennyire halvány
PAD = 10            # megegyezik a stíluslap `QListWidget::item` bal/jobb belső margójával
NO_W, TIME_W = 38, 62
GAP = 14
HEADER_H = 24

# „DTS 5.1 24-48, FLAC 2.0 16-44” → „DTS 5.1 · FLAC 2.0”
_PAREN_TAIL = re.compile(r"\s*\(([^()]*)\)\s*$")
_CODECS = re.compile(r"\b(DTS(?:-HD)?|FLAC|AC-?3|E-?AC-?3|TRUEHD|PCM|LPCM|AAC|MP3|OPUS|VORBIS)\b", re.I)


def split_mka_name(path: str, title: str) -> tuple[str, str]:
    """(megjelenítendő cím, hangsávok) egy MKA/MKV-hoz; más fájlnál (cím, "").

    A kodek-leírást csak akkor emeljük ki, ha a cím a fájlnév (tag nélküli MKA), egyébként a
    cím érintetlen marad."""
    if os.path.splitext(path)[1].lower() not in (".mka", ".mkv"):
        return title, ""
    stem = os.path.splitext(os.path.basename(path))[0]
    if title and title != stem and title != os.path.basename(path):
        return title, ""
    m = _PAREN_TAIL.search(stem)
    if not m or not _CODECS.search(m.group(1)):
        return stem, ""
    tracks = []
    for part in m.group(1).split(","):
        words = part.strip().split()
        # a kodeknév és a csatornaszám ("DTS 5.1"), a bitmélység/mintavétel nélkül
        keep = words[:2] if len(words) > 1 and re.fullmatch(r"\d(\.\d)?", words[1]) else words[:1]
        if keep:
            tracks.append(" ".join(keep))
    return stem[:m.start()].rstrip(" -–"), " · ".join(tracks)


# a kodekek a formátumcímkék neonszínét kapják (DTS ≈ MKA, AC3 ≈ M4A …)
_CODEC_KEY = {"DTS": "MKA", "DTS-HD": "MKA", "AC3": "M4A", "AC-3": "M4A", "EAC3": "M4A",
              "TRUEHD": "OGG", "PCM": "WAV", "LPCM": "WAV"}


def codec_color(label: str) -> QColor:
    """A hangsáv-feliratból („DTS 5.1”) a neonszín: a kodek neve szerint."""
    codec = label.split(" ")[0].upper()
    key = _CODEC_KEY.get(codec, codec)
    return QColor(style.FORMAT_COLORS.get(key, style.FORMAT_OTHER))


def tracks_from_label(extra: str) -> list[dict]:
    """„DTS 5.1 · FLAC 2.0” → [{label, id}]: a fájlnévből kiolvasott sávok, a fájlbeli sorrendben."""
    return [{"label": t.strip(), "id": i} for i, t in enumerate(extra.split("·"), 1) if t.strip()]


class _Delegate(QStyledItemDelegate):
    def __init__(self, view: "TrackList") -> None:
        super().__init__(view)
        self.view = view

    def sizeHint(self, option, index):  # noqa: N802
        # a sor mindig a lista szélességű (a hosszú cím rövidül, nem görgetünk vízszintesen)
        return QSize(self.view.viewport().width(), 30)

    def paint(self, p: QPainter, option, index) -> None:
        opt = option.__class__(option)
        self.initStyleOption(opt, index)
        text_opt = opt.text
        opt.text = ""
        widget = opt.widget
        st = widget.style() if widget else None
        if st:
            st.drawControl(QStyle.CE_ItemViewItem, opt, p, widget)  # háttér, kijelölés, vonal
        sel = bool(opt.state & QStyle.State_Selected)
        hot = bool(opt.state & QStyle.State_MouseOver)
        strong = QColor(style.TEXT0)
        dim = QColor(style.TEXT2)
        mid = QColor(style.TEXT1)
        no_x, title_x, time_x, extra_x, extra_w = self.view.column_geometry(opt.rect)
        r = opt.rect
        p.save()
        p.setClipRect(r)
        fm = QFontMetrics(opt.font)
        missing = bool(index.data(ROLE_MISSING))
        badge_w = fm.horizontalAdvance(MISSING_TEXT) + 14 if missing else 0
        if missing:
            p.setOpacity(MISSING_OPACITY)

        def cell(x, w, text, color, align, elide=Qt.ElideRight):
            p.setPen(color)
            shown = fm.elidedText(text, elide, max(w, 0))
            p.drawText(QRect(x, r.top(), w, r.height()), align | Qt.AlignVCenter, shown)

        cell(no_x, NO_W, index.data(ROLE_NO) or "", strong if sel else dim, Qt.AlignRight)
        title_w = (extra_x - title_x - GAP if extra_w else time_x - title_x - GAP)
        if missing:
            title_w -= badge_w + 8
        cell(title_x, title_w, index.data(ROLE_TITLE) or text_opt, strong if (sel or hot) else mid, Qt.AlignLeft,
             Qt.ElideMiddle)  # hosszú névnél az eleje és a vége is látszik
        if extra_w:
            self._paint_extra(p, QRect(extra_x, r.top(), extra_w, r.height()), index, fm, dim)
        cell(time_x, TIME_W, index.data(ROLE_TIME) or "", mid, Qt.AlignRight)
        if missing:
            p.setOpacity(1.0)
            self._paint_missing(p, QRect(title_x + max(title_w, 0) + 8, r.top(), badge_w, r.height()), fm)
        p.restore()

    @staticmethod
    def _paint_missing(p: QPainter, rect: QRect, fm: QFontMetrics) -> None:
        """„Eltűnt” címke: a fájl a legutóbbi beolvasáskor nem volt meg a lemezen."""
        color = QColor(style.MISSING)
        box = QRect(rect.left(), rect.center().y() - fm.height() // 2 - 1, rect.width(), fm.height() + 2)
        fill = QColor(color)
        fill.setAlpha(30)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(color)
        p.setBrush(fill)
        p.drawRoundedRect(box, 4, 4)
        p.drawText(box, Qt.AlignCenter, MISSING_TEXT)


    def _paint_extra(self, p: QPainter, rect: QRect, index, fm: QFontMetrics, dim: QColor) -> None:
        """Hangsávok: neonszínű hivatkozások (▾ = lenyíló menü); formátum: neonszínű felirat.

        A most szóló fájl aktív sávja világít, a többi halványabb."""
        tracks = index.data(ROLE_TRACKS) or []
        if not tracks:
            fmt = index.data(ROLE_EXTRA) or ""
            if fmt:
                self._glow_text(p, rect, fmt, codec_color(fmt) if fmt.split(" ")[0].upper() in _CODEC_KEY
                                else QColor(style.FORMAT_COLORS.get(fmt.upper(), style.FORMAT_OTHER)), fm, True)
            return
        active = index.data(ROLE_ACTIVE)
        x = rect.left()
        for n, t in enumerate(tracks):
            if n:
                p.setPen(dim)
                p.drawText(QRect(x, rect.top(), 14, rect.height()), Qt.AlignCenter, "·")
                x += 14
            w = fm.horizontalAdvance(t["label"])
            color = codec_color(t["label"])
            on = active is None or t["id"] == active
            if not on:
                color.setAlpha(95)
            self._glow_text(p, QRect(x, rect.top(), w + 2, rect.height()), t["label"], color, fm, on)
            x += w
        p.setPen(dim)
        p.drawText(QRect(x + 4, rect.top(), 14, rect.height()), Qt.AlignLeft | Qt.AlignVCenter, "▾")

    @staticmethod
    def _glow_text(p: QPainter, rect: QRect, text: str, color: QColor, fm: QFontMetrics, glow: bool) -> None:
        """Neon hatás: a szöveg körül halvány, elmosódott „fény” (8 irányba eltolt másolat)."""
        flags = Qt.AlignLeft | Qt.AlignVCenter
        if glow:
            halo = QColor(color)
            halo.setAlpha(34)
            p.setPen(halo)
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
                p.drawText(rect.translated(dx, dy), flags, text)
        p.setPen(color)
        p.drawText(rect, flags, text)


class _Header(QWidget):
    def __init__(self, view: "TrackList") -> None:
        super().__init__(view)
        self.view = view
        self.extra_title = ""
        self.setFixedHeight(HEADER_H)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(style.BG1))
        p.setPen(QColor(style.LINE))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        f = p.font()
        f.setPointSizeF(max(f.pointSizeF() - 2.5, 7.0))
        f.setBold(True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
        p.setFont(f)
        p.setPen(QColor(style.TEXT2))
        no_x, title_x, time_x, extra_x, extra_w = self.view.column_geometry(self.rect())
        h = self.height() - 1

        def head(x, w, text, align):
            p.drawText(QRect(x, 0, w, h), align | Qt.AlignVCenter, text)

        head(no_x, NO_W, "#", Qt.AlignRight)
        head(title_x, 200, "CÍM", Qt.AlignLeft)
        if extra_w:
            head(extra_x, extra_w, self.extra_title.upper(), Qt.AlignLeft)
        head(time_x, TIME_W, "IDŐ", Qt.AlignRight)
        p.end()


class TrackList(QListWidget):
    """Táblázatos számlista (fejléccel); a sorok a `set_rows`-szal töltődnek."""

    track_link_clicked = Signal(int, object)   # sor, a kattintás globális helye

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._extra_w = 0
        self.setItemDelegate(_Delegate(self))
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setViewportMargins(0, HEADER_H, 0, 0)
        self._header = _Header(self)
        self._relayout()

    # ---------- oszlopok ----------
    def column_geometry(self, rect) -> tuple[int, int, int, int, int]:
        """(sorszám-x, cím-x, idő-x, extra-x, extra-szélesség) a megadott sor/fejléc-téglalaphoz."""
        left, right = rect.left() + PAD, rect.right() - PAD
        time_x = right - TIME_W
        no_x = left
        title_x = no_x + NO_W + GAP
        extra_w = self._extra_w
        extra_x = time_x - GAP - extra_w if extra_w else time_x
        return no_x, title_x, time_x, extra_x, extra_w

    def set_rows(self, rows: list[dict], extra_title: str = "Hangsávok") -> None:
        """rows: {no, title, extra, time, path, data}. Az extra oszlop csak akkor jelenik meg,
        ha van benne valami; a szélessége a leghosszabb tartalomhoz igazodik."""
        self.clear()
        for row in rows:
            item = QListWidgetItem(row["title"])
            tip = f"{row['title']}\n{row['path']}" if row["title"] else row["path"]
            if row.get("missing"):
                tip += "\n\nEltűnt: a legutóbbi beolvasáskor a fájl nem volt meg a lemezen."
            item.setToolTip(tip)
            item.setData(ROLE_MISSING, bool(row.get("missing")))
            item.setData(Qt.UserRole, row["data"])
            item.setData(ROLE_NO, row["no"])
            item.setData(ROLE_TITLE, row["title"])
            item.setData(ROLE_EXTRA, row.get("extra", ""))
            item.setData(ROLE_TRACKS, row.get("tracks") or [])
            item.setData(ROLE_TIME, row["time"])
            self.addItem(item)
        fm = QFontMetrics(self.font())
        def need(r: dict) -> int:
            if r.get("tracks"):  # hivatkozások: feliratok + elválasztók + ▾
                labels = [t["label"] for t in r["tracks"]]
                return sum(fm.horizontalAdvance(x) for x in labels) + 14 * (len(labels) - 1) + 24
            return fm.horizontalAdvance(r.get("extra", "")) + 6
        widest = max((need(r) for r in rows), default=0)
        self._extra_w = min(widest, 260) if widest > 6 else 0
        self._header.extra_title = extra_title
        self._header.update()
        self.viewport().update()

    def set_active_track(self, row: int | None, track_id: int | None) -> None:
        """A most szóló sor aktív hangsávja (a többi sorban nincs kiemelés)."""
        for i in range(self.count()):
            self.item(i).setData(ROLE_ACTIVE, track_id if i == row else None)
        self.viewport().update()

    def _link_at(self, pos):
        """(sor), ha a pozíció egy hangsáv-hivatkozás fölött van; különben None."""
        item = self.itemAt(pos)
        if item is None or not item.data(ROLE_TRACKS) or not self._extra_w:
            return None
        rect = self.visualItemRect(item)
        _no, _tx, _timex, extra_x, extra_w = self.column_geometry(rect)
        return self.row(item) if extra_x <= pos.x() <= extra_x + extra_w else None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self.viewport().setCursor(Qt.PointingHandCursor if self._link_at(event.position().toPoint()) is not None
                                  else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            row = self._link_at(event.position().toPoint())
            if row is not None:
                self.setCurrentRow(row)
                self.track_link_clicked.emit(row, event.globalPosition().toPoint())
                return
        super().mousePressEvent(event)

    # ---------- a fejléc a lista tetején ----------
    def _relayout(self) -> None:
        fw = self.frameWidth()
        self._header.setGeometry(fw, fw, self.viewport().width(), HEADER_H)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._relayout()
