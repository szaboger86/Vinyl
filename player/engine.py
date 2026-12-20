"""Lejátszó motor: az mpv (python-mpv) beburkolva Qt-jelekkel.

Az mpv a saját szálán hív vissza; a Qt-jelek ezt biztonságosan átviszik a főszálra.
"""

import locale

from PySide6.QtCore import QObject, Signal

try:
    import mpv
    MPV_ERROR = ""
except (ImportError, OSError) as exc:  # nincs python-mpv vagy libmpv
    mpv = None
    MPV_ERROR = str(exc)


# a hangszínszabályzó sávjainak középfrekvenciái (Hz)
EQ_BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 6000, 8000, 12000, 16000)
# a korábbi, 10 sávos változat sávjai (a mentett beállítások átvételéhez)
OLD_EQ_BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)


class Player(QObject):
    position_changed = Signal(float)   # mp
    duration_changed = Signal(float)   # mp
    playing_changed = Signal(bool)     # True = szól, False = szünet/megállt
    track_ended = Signal()             # a szám magától végigért
    failed = Signal(str)               # nem sikerült lejátszani

    def __init__(self) -> None:
        super().__init__()
        if mpv is None:
            raise RuntimeError(MPV_ERROR)
        # ezeknek az mpv létrehozása előtt kell létezniük: az mpv szála azonnal hívja a figyelőket
        self._closed = False  # leállítás után minden lekérdezés biztonságos alapértéket ad
        self.volume = 100
        # az mpv megköveteli a „C” számformátumot (a Qt átállítja)
        locale.setlocale(locale.LC_NUMERIC, "C")
        self._mpv = mpv.MPV(
            vid="no", input_default_bindings=False, input_vo_keyboard=False,
            osc=False, ytdl=False,
        )
        self._mpv.observe_property("time-pos", self._on_pos)
        self._mpv.observe_property("duration", self._on_duration)
        self._mpv.observe_property("pause", self._on_pause)
        self._mpv.observe_property("idle-active", self._on_pause)
        self._mpv.event_callback("end-file")(self._on_end)

    # ---------- visszahívások (az mpv szálából) ----------
    def _on_pos(self, _name, value) -> None:
        if value is not None:
            self.position_changed.emit(float(value))

    def _on_duration(self, _name, value) -> None:
        if value is not None:
            self.duration_changed.emit(float(value))

    def _on_pause(self, _name, _value) -> None:
        if not self._closed:
            self.playing_changed.emit(self.is_playing)

    def _on_end(self, event) -> None:
        info = event.as_dict()
        reason = info.get("reason", b"")
        if reason == b"eof":
            self.track_ended.emit()
        elif reason == b"error":
            self.failed.emit("A fájl nem játszható le.")

    # ---------- vezérlés ----------
    @property
    def is_playing(self) -> bool:
        if self._closed:
            return False
        return not self._mpv.idle_active and not self._mpv.pause

    def position(self) -> float | None:
        """A jelenlegi lejátszási pozíció másodpercben (azonnal, nem a jelből)."""
        if self._closed:
            return None
        try:
            value = self._mpv.time_pos
        except Exception:
            return None
        return float(value) if value is not None else None

    def duration(self) -> float:
        """A szám hossza másodpercben (0, ha még nem ismert)."""
        if self._closed:
            return 0.0
        try:
            value = self._mpv.duration
        except Exception:
            return 0.0
        return float(value) if value else 0.0

    @property
    def is_idle(self) -> bool:
        return self._closed or bool(self._mpv.idle_active)

    def play(self, path: str) -> None:
        if self._closed:
            return
        self._mpv.pause = False
        self._mpv.play(path)

    def toggle_pause(self) -> None:
        if not self._closed and not self._mpv.idle_active:
            self._mpv.pause = not self._mpv.pause

    def stop(self) -> None:
        if not self._closed:
            self._mpv.stop()

    def seek(self, seconds: float) -> None:
        if not self._closed and not self._mpv.idle_active:
            self._mpv.seek(seconds, reference="absolute")

    def set_volume(self, percent: int) -> None:
        self.volume = percent
        if not self._closed:
            self._mpv.volume = percent

    def set_muted(self, muted: bool) -> None:
        if not self._closed:
            self._mpv.mute = muted

    def set_equalizer(self, gains: list[float] | None, preamp: float = 0.0) -> None:
        """Hangszínszabályzó: sávonkénti erősítés dB-ben (None = kikapcsolva).

        Az mpv `af` szűrőláncába (lavfi) kerül; lejátszás közben is azonnal érvényesül.
        """
        if self._closed:
            return
        if gains is None:
            chain = ""
        else:
            parts = [f"volume={preamp:.1f}dB"] if preamp else []
            parts += [
                f"equalizer=f={freq}:width_type=o:w=1:g={gain:.1f}"
                for freq, gain in zip(EQ_BANDS, gains) if gain
            ]
            chain = f"lavfi=[{','.join(parts)}]" if parts else ""
        try:
            self._mpv.af = chain
        except Exception:
            pass  # a szűrő hibája ne állítsa meg a lejátszást

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True  # innentől semmi sem nyúl az mpv-hez
        self._mpv.terminate()
