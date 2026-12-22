"""Képernyőn megjelenő hangerő-visszajelzés (OSD), amikor a soundbart a távirányítóval állítják.

KDE Plasmán a rendszer saját OSD-je jelenik meg (minden ablak fölött, Waylanden is, ahol a program
maga nem tehetne ki ilyen ablakot). Máshol a hívó által megadott tartalék (az ablakon belüli sáv).
"""

import logging
import shutil
from collections.abc import Callable

from PySide6.QtCore import QObject, QProcess

LOG = logging.getLogger("vinyl.ui")
SERVICE = ("org.kde.plasmashell", "/org/kde/osdService", "org.kde.osdService")


class VolumeOsd(QObject):
    def __init__(self, fallback: Callable[[str], None], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._fallback = fallback
        self._busctl = shutil.which("busctl")
        self._next: tuple[int, bool] | None = None
        self._current: tuple[int, bool] | None = None
        self._proc = QProcess(self)
        self._proc.finished.connect(self._finished)

    def show_volume(self, percent: int, muted: bool) -> None:
        """Gyors gombnyomásoknál egyszerre egy hívás fut, és mindig a legfrissebb érték következik."""
        self._next = (percent, muted)
        self._send()

    def _send(self) -> None:
        if self._next is None or self._proc.state() != QProcess.NotRunning:
            return
        self._current, self._next = self._next, None
        percent, muted = self._current
        if not self._busctl:
            self._fallback(self._text(percent, muted))
            return
        if muted:
            call = ["showText", "ss", "audio-volume-muted", "Soundbar némítva"]
        else:
            level = "low" if percent < 34 else "medium" if percent < 67 else "high"
            call = ["mediaPlayerVolumeChanged", "iss", str(percent), "Soundbar", f"audio-volume-{level}"]
        self._proc.start(self._busctl, ["--user", "--quiet", "--timeout=2", "--auto-start=no",
                                        "call", *SERVICE, *call])

    def _finished(self, code: int, _status) -> None:
        if code and self._current:
            LOG.info("A Plasma OSD-je nem érhető el, helyette az ablakon belül jelenik meg")
            self._busctl = None
            self._fallback(self._text(*self._current))
        self._send()

    @staticmethod
    def _text(percent: int, muted: bool) -> str:
        return "Soundbar némítva" if muted else f"Soundbar hangereje: {percent}%"

    def shutdown(self) -> None:
        self._next = None
        self._proc.finished.disconnect(self._finished)
        self._proc.waitForFinished(500)
