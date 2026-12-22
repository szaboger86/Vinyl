"""„Most szól” a rádió honlapjáról, ahol maga az adás nem küld számcímet.

A honlapok saját lejátszója is ezekből a nyilvános JSON-címekből dolgozik. Csak hallgatás közben,
az éppen szóló állomásét kérdezzük le, a következő szám várható kezdetekor (15–60 mp-enként).
Ezek nem dokumentált szolgáltatások: ha megszűnnek vagy megváltoznak, az állomás neve marad.
"""

import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from PySide6.QtCore import QObject, QTimer, Signal

from app_log import LOG
from library import webinfo
from library.radio import Station

MIN_WAIT, MAX_WAIT = 15, 60  # mp két lekérés között
STALE = 600                  # ennél régebbi választ nem hiszünk el (a kiszolgáló gyorsítótára)
OVERRUN = 45                 # a szám vége után ennyivel már reklám vagy beszéd megy


def _title(song: dict) -> str:
    artist, title = (" ".join(str(song.get(k) or "").split()) for k in ("artist", "title"))
    return f"{artist} – {title}" if artist and title else ""


def parse_retro(data: dict, now: datetime | None = None) -> tuple[str, float]:
    """(előadó – cím vagy üres, ennyi mp múlva érdemes újra kérdezni)"""
    now = now or datetime.now(ZoneInfo("Europe/Budapest")).replace(tzinfo=None)
    t = data["time_current"]
    server = datetime(*(int(t[k]) for k in ("year", "month", "date", "hours", "minutes", "seconds")))
    if abs((now - server).total_seconds()) > STALE:
        return "", MAX_WAIT
    songs = data["player"]
    song = songs[0]
    played = (server - datetime.fromisoformat(song["idopont"])).total_seconds()
    length = int(song.get("length") or 0) / 1000
    over = song.get("status") != "playing" or (length and played > length + OVERRUN)
    wait = MIN_WAIT
    if len(songs) > 1 and songs[1].get("idopont"):
        wait = (datetime.fromisoformat(songs[1]["idopont"]) - server).total_seconds() + 2
    return "" if over else _title(song), wait


def parse_paradise(data: dict) -> tuple[str, float]:
    return _title(data), float(data.get("time") or 0) + 2


# állomás (Station.key): (cím, feldolgozó)
SOURCES = {
    # az időbélyeg nélkül a kiszolgáló akár másfél órás választ ad a gyorsítótárából
    "builtin:Retro Rádió": ("https://retroradio.hu/stream/stream.php?_={time}", parse_retro),
    "builtin:Radio Paradise": ("https://api.radioparadise.com/api/now_playing?chan=0", parse_paradise),
}


class NowPlaying(QObject):
    """A szóló állomás számcímét figyeli; a `title` jel csak változáskor jön (üres: nem ismert)."""

    title = Signal(str)
    _fetched = Signal(int, str, float)  # belső: a háttérszálból a főszálra

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._station: Station | None = None
        self._gen = 0
        self._last = ""
        self._failed = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fetch)
        self._fetched.connect(self._received)

    def start(self, st: Station) -> None:
        if st is self._station:
            return
        self.stop()
        if st.key in SOURCES:
            self._station = st
            self._fetch()

    def stop(self) -> None:
        self._gen += 1  # az úton lévő válasz már nem számít
        self._station, self._last, self._failed = None, "", False
        self._timer.stop()

    def _fetch(self) -> None:
        url, parse = SOURCES[self._station.key]
        threading.Thread(target=self._work, args=(self._gen, url.format(time=int(time.time())), parse),
                         daemon=True).start()

    def _work(self, gen: int, url: str, parse) -> None:
        try:
            title, wait = parse(webinfo._get_json(url, retries=0))
        except (webinfo.Offline, LookupError, TypeError, ValueError, AttributeError) as exc:
            if not self._failed:  # sorozatos hibánál egyszer elég
                LOG.info("A számcím nem olvasható az állomás honlapjáról: %r", exc)
            self._failed = True
            title, wait = "", MAX_WAIT
        else:
            self._failed = False
        try:
            self._fetched.emit(gen, title, wait)
        except RuntimeError:  # közben a program kilépett
            pass

    def _received(self, gen: int, title: str, wait: float) -> None:
        if gen != self._gen:
            return
        self._timer.start(int(min(max(wait, MIN_WAIT), MAX_WAIT) * 1000))
        if title != self._last:
            self._last = title
            self.title.emit(title)
