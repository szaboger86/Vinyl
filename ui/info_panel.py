"""A jobb panel „INFÓ AZ INTERNETRŐL” része: a lejátszott szám, album és előadó leírása.

Az adatok a MusicBrainzről és a Wikipédiáról jönnek (library/webinfo.py), háttérszálon, hogy
a felület ne akadjon. Ha a számról nincs internetes leírás (vagy ki van kapcsolva a letöltés,
vagy nincs hálózat), a „Szám” részben a fájl címkéi és műszaki adatai látszanak.
Az album borítója halványan, vízjelként a szöveg mögött.
"""

import html
import threading

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from library import webinfo
from library.covers import cover_for_track, embedded_cover
from library.scanner import UNKNOWN_ARTIST
from library.tags import TAG_FIELDS, read_tags, read_tech
from ui import style

WATERMARK_OPACITY = 10  # a vízjel-borító alapértelmezett erőssége (%), a Beállításokban állítható
LOADING, OFFLINE = "loading", "offline"  # egy szakasz állapota adat helyett

ARTIST_TYPES = {"Group": "együttes", "Person": "előadó", "Orchestra": "zenekar", "Choir": "kórus",
                "Character": "szereplő"}
ALBUM_TYPES = {"Album": "nagylemez", "Single": "kislemez", "EP": "EP", "Broadcast": "adás"}
WIKI_NAMES = {"hu": "magyar Wikipédia", "en": "angol Wikipédia"}


def hu_date(value: str) -> str:
    """1976-10-11 -> 1976.10.11.; 1976 -> 1976"""
    if not value:
        return ""
    return value.replace("-", ".") + ("." if len(value) > 4 else "")


class _Fetcher(QObject):
    """Egyetlen háttérszál: mindig csak a legutóbb kért számmal foglalkozik."""

    result = Signal(int, str, object)  # (kérés sorszáma, szakasz, adat / LOADING / OFFLINE)

    def __init__(self) -> None:
        super().__init__()
        self._request = None
        self._generation = 0
        self._wake = threading.Event()
        threading.Thread(target=self._run, name="webinfo", daemon=True).start()

    def request(self, artist: str, album: str, title: str) -> int:
        self._generation += 1
        self._request = (self._generation, artist, album, title)
        self._wake.set()
        return self._generation

    def _stale(self, gen: int) -> bool:
        return gen != self._generation

    def _run(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            gen, artist, album, title = self._request
            try:
                self._fetch(gen, artist, album, title)
            except Exception:  # egy váratlan válasz se állítsa le a szálat
                webinfo.LOG.exception("Webinfó: váratlan hiba (%s)", artist)
                self.result.emit(gen, "artist", OFFLINE)

    def _fetch(self, gen: int, artist: str, album: str, title: str) -> None:
        try:
            a = webinfo.artist_info(artist)
        except webinfo.Offline as exc:
            webinfo.LOG.info("Webinfó nem érhető el: %s", exc)
            self.result.emit(gen, "artist", OFFLINE)
            return
        if self._stale(gen):
            return
        self.result.emit(gen, "artist", a)
        if not a:
            self.result.emit(gen, "album", None)
            self.result.emit(gen, "track", None)
            return
        for section, call, arg in (("album", webinfo.album_info, album),
                                   ("track", webinfo.track_info, title)):
            if self._stale(gen):
                return
            if not arg:
                self.result.emit(gen, section, None)
                continue
            try:
                data = call(a["mbid"], arg)
            except webinfo.Offline as exc:
                webinfo.LOG.info("Webinfó nem érhető el: %s", exc)
                data = OFFLINE
            if not self._stale(gen):
                self.result.emit(gen, section, data)


class InfoPanel(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.web_enabled = True
        self.cover_enabled = True
        self.cover_opacity = WATERMARK_OPACITY
        self._track: dict | None = None
        self._row: dict | None = None
        self._tags: dict[str, str] = {}
        self._tech: list[tuple[str, str]] = []
        self._sections: dict[str, object] = {}
        self._gen = 0
        self._cover: QPixmap | None = None
        self._fetcher = _Fetcher()
        self._fetcher.result.connect(self._on_result)

        # a gyerekek átlátszók, hogy a vízjel átlátsszon rajtuk
        self.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget, QLabel "
                           "{ background: transparent; border: none; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.RichText)
        self.text.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.text.setOpenExternalLinks(True)
        self.text.setContentsMargins(14, 12, 14, 12)
        scroll.setWidget(self.text)
        lay.addWidget(scroll)
        self._render()

    # ---------- kívülről ----------
    def set_web_enabled(self, on: bool) -> None:
        if on == self.web_enabled:
            return
        self.web_enabled = on
        if self._track:
            self.show_track(self._track, self._row)

    def set_watermark(self, enabled: bool, opacity: int) -> None:
        """A háttérborító ki/be és erőssége (%) – azonnal újrarajzol."""
        self.cover_enabled, self.cover_opacity = enabled, opacity
        self.update()

    def show_track(self, track: dict, row: dict | None) -> None:
        """track: a lejátszási sor eleme (path, title, artist, album); row: a tár sora, ha van."""
        self._track, self._row = track, row
        path = track["path"]
        self._tags = read_tags(path)
        self._tech = read_tech(path)
        self._load_cover(path)
        artist = (row or {}).get("group_artist") or track.get("artist") or ""
        album = (row or {}).get("album") or track.get("album") or ""
        title = self._tags.get("title") or track.get("title") or ""
        self._sections = {}
        if self.web_enabled and artist and artist != UNKNOWN_ARTIST:
            self._sections = {"artist": LOADING, "album": LOADING, "track": LOADING}
            self._gen = self._fetcher.request(artist, album, title)
        else:
            self._gen = -1  # a még úton lévő válaszok már nem ide valók
        self._render()
        self.update()

    def refresh_style(self) -> None:
        """Témaváltás után: a szöveg színei a stíluslapból jönnek, újra kell rajzolni."""
        self._render()
        self.update()

    # ---------- háttérszál válaszai ----------
    def _on_result(self, gen: int, section: str, data) -> None:
        if gen != self._gen:
            return
        self._sections[section] = data
        if section == "artist" and data in (None, OFFLINE):
            self._sections.update(album=None, track=None)
        self._render()

    # ---------- megjelenítés ----------
    def _load_cover(self, path: str) -> None:
        self._cover = None
        image = cover_for_track(path)
        pm = QPixmap()
        if image and pm.load(image):
            self._cover = pm
            return
        data = embedded_cover(path)
        if data and pm.loadFromData(data):
            self._cover = pm

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(style.BG0))
        if self.cover_enabled and self._cover is not None and not self._cover.isNull():
            # vízjel: a panelt kitöltő, középre igazított, halvány borító
            w, h = self.width(), self.height()
            pm = self._cover
            scale = max(w / pm.width(), h / pm.height())
            sw, sh = pm.width() * scale, pm.height() * scale
            p.setOpacity(self.cover_opacity / 100)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(QRectF((w - sw) / 2, (h - sh) / 2, sw, sh), pm, QRectF(pm.rect()))
        p.end()

    def _render(self) -> None:
        dim, accent = style.TEXT2, style.ACCENT
        e = html.escape
        if not self._track:
            self.text.setText(f"<p style='color:{dim}'>Indíts el egy számot: itt látszik majd "
                              "az előadóról, az albumról és a számról szóló leírás.</p>")
            return
        t, tags = self._track, self._tags
        title = tags.get("title") or t.get("title", "")
        artist = tags.get("artist") or t.get("artist", "")
        album = tags.get("album") or t.get("album", "")
        year = tags.get("date", "")[:4]
        parts = [f"<p style='margin:0'><span style='font-size:15px; font-weight:600'>{e(title)}</span><br>"
                 f"<span style='color:{dim}'>{e(artist)} — {e(album)}"
                 f"{' · ' + e(year) if year else ''}</span></p>"]

        def heading(text: str, extra: str = "") -> str:
            tail = f"&nbsp;&nbsp;<span style='color:{dim}'>{e(extra)}</span>" if extra else ""
            return (f"<p style='margin-top:14px; margin-bottom:2px'><span style='color:{accent}; "
                    f"font-size:11px; font-weight:700'>{e(text.upper())}</span>{tail}</p>")

        def wiki(w: dict | None) -> str:
            if not w:
                return ""
            text = e(w["text"]).replace("\n", "<br>")
            link = (f"<br><a href='{e(w['url'])}' style='color:{accent}'>"
                    f"Tovább: {WIKI_NAMES.get(w['lang'], 'Wikipédia')} ›</a>") if w.get("url") else ""
            return f"<p style='margin:0'>{text}{link}</p>"

        def waiting(state) -> str:
            msg = "Keresés az interneten…" if state == LOADING else "Az internetes adatbázis most nem érhető el."
            return f"<p style='margin:0; color:{dim}'>{msg}</p>"

        sec = self._sections
        a = sec.get("artist")
        if a in (LOADING, OFFLINE):
            parts += [heading("Előadó"), waiting(a)]
        elif a:
            span = "–".join(x for x in (a["begin"][:4], a["end"][:4]) if x)
            extra = " · ".join(x for x in (ARTIST_TYPES.get(a["type"], ""), a["area"], span) if x)
            parts.append(heading(a["name"], extra))
            parts.append(wiki(a["wiki"]) or
                         f"<p style='margin:0; color:{dim}'>{e(a['disambiguation'] or 'Nincs leírás.')}</p>")

        al = sec.get("album")
        if al in (LOADING, OFFLINE) and a not in (LOADING, OFFLINE):
            parts += [heading("Album"), waiting(al)]
        elif isinstance(al, dict):
            extra = " · ".join(x for x in (ALBUM_TYPES.get(al["type"], al["type"].lower()),
                                           hu_date(al["date"])) if x)
            parts.append(heading(al["title"], extra))
            parts.append(wiki(al["wiki"]) or f"<p style='margin:0; color:{dim}'>Nincs leírás.</p>")

        tr = sec.get("track")
        if isinstance(tr, dict) and tr.get("wiki"):
            parts.append(heading(tr["title"], hu_date(tr["date"])))
            parts.append(wiki(tr["wiki"]))
        else:
            if tr == LOADING and a not in (LOADING, OFFLINE):
                parts += [heading("Szám"), waiting(tr)]
            parts.append(self._file_section(heading))
        self.text.setText("".join(parts))

    def _file_section(self, heading) -> str:
        """A fájl címkéi és műszaki adatai (ha a számról nincs internetes leírás)."""
        e, dim = html.escape, style.TEXT2
        rows = [(label, self._tags[key]) for key, label in TAG_FIELDS if self._tags.get(key)]
        rows += self._tech
        if not rows:
            return ""
        cells = "".join(f"<tr><td style='color:{dim}; padding-right:10px'>{e(k)}</td>"
                        f"<td>{e(v)}</td></tr>" for k, v in rows)
        note = "" if self._tags else (f"<p style='margin:0; color:{dim}'>A fájlban nincsenek "
                                      "olvasható címkék.</p>")
        return heading("A fájl adatai") + note + f"<table cellspacing='0' cellpadding='1'>{cells}</table>"
