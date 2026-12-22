"""Egy streamcím kipróbálása hang nélkül: elindul-e, milyen a kodek és a bitráta."""

import locale

from PySide6.QtCore import QObject, QTimer, Signal

from library.radio import text_of
from player import engine

TIMEOUT = 15_000      # ms: ennyi idő alatt sem indult el
BITRATE_WAIT = 3000   # ms: betöltés után legfeljebb ennyit vár a bitráta kiderülésére
POLL = 200
CODECS = {"mp3": "MP3", "mp3float": "MP3", "aac": "AAC", "flac": "FLAC", "opus": "OPUS", "vorbis": "OGG"}
# a mért bitráta ingadozik: a szokásos értékek valamelyikére kerekítjük
COMMON = (32, 48, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)


def _bitrate(codec: str, declared, measured) -> int:
    """kbit/s, vagy 0, ha nem ismert. A kiszolgáló által közölt érték FLAC-nál nem a valódi."""
    if codec != "FLAC":
        try:
            return int(text_of(declared).split(",")[0])
        except ValueError:
            pass
    kbit = round((measured or 0) / 1000)
    nearest = min(COMMON, key=lambda c: abs(c - kbit))
    return nearest if codec != "FLAC" and abs(nearest - kbit) <= nearest * 0.1 else kbit


class StreamProbe(QObject):
    done = Signal(dict)   # {"codec", "bitrate", "name"}
    failed = Signal(str)
    _ended = Signal(object)  # belső: az mpv szálából a főszálra

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mpv = None
        self._elapsed = self._loaded_at = 0
        self._timer = QTimer(self)
        self._timer.setInterval(POLL)
        self._timer.timeout.connect(self._poll)
        self._ended.connect(self._on_ended)

    @property
    def running(self) -> bool:
        return self._mpv is not None

    def start(self, url: str) -> None:
        self.cancel()
        if engine.mpv is None:
            self.failed.emit("A lejátszó nem érhető el.")
            return
        locale.setlocale(locale.LC_NUMERIC, "C")  # enélkül az mpv összeomlik (a Qt átállítja)
        m = self._mpv = engine.mpv.MPV(vid="no", ao="null", ytdl=False, input_default_bindings=False,
                                       input_vo_keyboard=False, osc=False, network_timeout=10)
        self._elapsed, self._loaded_at = 0, -1
        m.event_callback("end-file")(
            lambda event: self._ended.emit(m) if event.as_dict().get("reason") in (b"error", b"eof") else None)
        m.play(url)
        self._timer.start()

    def cancel(self) -> None:
        self._timer.stop()
        m, self._mpv = self._mpv, None
        if m:
            m.terminate()

    def _on_ended(self, m) -> None:
        if m is self._mpv:  # egy korábbi próba késve érkező jelzése nem számít
            self._fail("A cím nem játszható le.")

    def _fail(self, text: str) -> None:
        self.cancel()
        self.failed.emit(text)

    def _poll(self) -> None:
        self._elapsed += POLL
        m = self._mpv
        name = m.audio_codec_name
        if not name:
            if self._elapsed >= TIMEOUT:
                self._fail("A kiszolgáló nem válaszol.")
            return
        if self._loaded_at < 0:
            self._loaded_at = self._elapsed
        codec, meta = CODECS.get(name, name.upper()), m.metadata or {}
        bitrate = _bitrate(codec, meta.get("icy-br"), m.audio_bitrate)
        if not bitrate and self._elapsed - self._loaded_at < BITRATE_WAIT:
            return
        self.cancel()
        self.done.emit({"codec": codec, "bitrate": bitrate, "name": text_of(meta.get("icy-name"))})
