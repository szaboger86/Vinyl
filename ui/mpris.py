"""MPRIS: a KDE Médialejátszó, a zárolási képernyő és a médiagombok csatlakozási pontja.

A szabványos D-Bus-felület (org.mpris.MediaPlayer2), amelyen át az asztal kiolvassa, mi szól, és
vezérli a lejátszást. A főablak adja az állapotot (`state`) és a műveleteket (`actions`); ez a
modul csak közvetít. Ha nincs D-Bus vagy hiányzik a QtDBus, a program enélkül működik.
"""

import logging
import os
from collections.abc import Callable

from PySide6.QtCore import ClassInfo, Property, QMetaType, QObject, QTimer, Signal, Slot
from PySide6.QtDBus import QDBusAbstractAdaptor, QDBusArgument, QDBusConnection, QDBusMessage, QDBusObjectPath

from app_version import APP_ID, APP_NAME

LOG = logging.getLogger("vinyl.ui")
PATH = "/org/mpris/MediaPlayer2"
SERVICE = f"org.mpris.MediaPlayer2.{APP_ID}"
PLAYER = "org.mpris.MediaPlayer2.Player"
UPDATE_DELAY = 50  # ms: az egyszerre érkező változások egy jelben mennek ki


def _us(seconds: float | None) -> int:
    return int((seconds or 0) * 1_000_000)


def metadata(track_id: str, title: str, artist: str, album: str, length: float, art: str) -> dict:
    """A szám adatai a szabvány kulcsaival; ami üres, kimarad. track_id: D-Bus-útvonal."""
    data = {"mpris:trackid": QDBusObjectPath(track_id), "xesam:title": title,
            "xesam:artist": [artist] if artist else None, "xesam:album": album,
            "mpris:length": _us(length), "mpris:artUrl": art}
    return {k: v for k, v in data.items() if v}


@ClassInfo({"D-Bus Interface": "org.mpris.MediaPlayer2"})
class _Root(QDBusAbstractAdaptor):
    def __init__(self, owner: "Mpris") -> None:
        super().__init__(owner)
        self._act = owner.actions

    Identity = Property(str, lambda _s: APP_NAME)
    DesktopEntry = Property(str, lambda _s: APP_ID)
    CanQuit = Property(bool, lambda _s: True)
    CanRaise = Property(bool, lambda _s: True)
    HasTrackList = Property(bool, lambda _s: False)
    SupportedUriSchemes = Property("QStringList", lambda _s: [])
    SupportedMimeTypes = Property("QStringList", lambda _s: [])

    @Slot()
    def Raise(self) -> None:  # noqa: N802
        self._act["raise"]()

    @Slot()
    def Quit(self) -> None:  # noqa: N802
        QTimer.singleShot(0, self._act["quit"])  # előbb a hívó megkapja a választ


@ClassInfo({"D-Bus Interface": PLAYER})
class _Player(QDBusAbstractAdaptor):
    Seeked = Signal("qlonglong")

    def __init__(self, owner: "Mpris") -> None:
        super().__init__(owner)
        self._act = owner.actions
        self._get = lambda key: owner.state()[key]
        self._position = owner.position

    def _set(self, action: str, value) -> None:
        self._act[action](value)

    PlaybackStatus = Property(str, lambda s: s._get("PlaybackStatus"))
    Metadata = Property("QVariantMap", lambda s: s._get("Metadata"))
    # egy szám ismétlése nincs: a KDE gombja (ki → lista → szám → ki) a „szám” helyett kikapcsol
    LoopStatus = Property(str, lambda s: s._get("LoopStatus"),
                          lambda s, v: s._set("repeat", v == "Playlist"))
    Shuffle = Property(bool, lambda s: s._get("Shuffle"), lambda s, v: s._set("shuffle", v))
    Volume = Property(float, lambda s: s._get("Volume"),
                      lambda s, v: s._set("volume", min(max(v, 0.0), 1.0)))
    Position = Property("qlonglong", lambda s: _us(s._position()))
    Rate = Property(float, lambda _s: 1.0, lambda _s, _v: None)
    MinimumRate = Property(float, lambda _s: 1.0)
    MaximumRate = Property(float, lambda _s: 1.0)
    CanGoNext = Property(bool, lambda s: s._get("CanGoNext"))
    CanGoPrevious = Property(bool, lambda s: s._get("CanGoPrevious"))
    CanPlay = Property(bool, lambda s: s._get("CanPlay"))
    CanPause = Property(bool, lambda s: s._get("CanPause"))
    CanSeek = Property(bool, lambda s: s._get("CanSeek"))
    CanControl = Property(bool, lambda _s: True)

    # A műveletek a válasz elküldése után futnak: némelyik párbeszédablakot nyithat (pl. a
    # soundbar-kérdés), és addig a hívó (a Plasma) sem várhat.
    def _later(self, action: str, *args) -> None:
        QTimer.singleShot(0, lambda: self._act[action](*args))

    @Slot()
    def Next(self) -> None:  # noqa: N802
        self._later("next")

    @Slot()
    def Previous(self) -> None:  # noqa: N802
        self._later("previous")

    @Slot()
    def PlayPause(self) -> None:  # noqa: N802
        self._later("toggle")

    @Slot()
    def Play(self) -> None:  # noqa: N802
        if self._get("PlaybackStatus") != "Playing":
            self._later("toggle")

    @Slot()
    def Pause(self) -> None:  # noqa: N802
        if self._get("PlaybackStatus") == "Playing":
            self._later("toggle")

    @Slot()
    def Stop(self) -> None:  # noqa: N802
        self._later("stop")

    @Slot("qlonglong")
    def Seek(self, offset: int) -> None:  # noqa: N802
        if self._get("CanSeek"):
            self._later("seek", max((self._position() or 0) + offset / 1_000_000, 0.0))

    @Slot(QDBusObjectPath, "qlonglong")
    def SetPosition(self, track: QDBusObjectPath, position: int) -> None:  # noqa: N802
        current = self._get("Metadata").get("mpris:trackid")
        if self._get("CanSeek") and position >= 0 and current and track.path() == current.path():
            self._later("seek", position / 1_000_000)

    @Slot(str)
    def OpenUri(self, _uri: str) -> None:  # noqa: N802
        """Külső cím megnyitása nem támogatott (SupportedUriSchemes üres)."""


class Mpris(QObject):
    def __init__(self, state: Callable[[], dict], position: Callable[[], float | None],
                 actions: dict[str, Callable], parent: QObject | None = None) -> None:
        """state: a változó tulajdonságok (PlaybackStatus, Metadata, …); position: mp-ben;
        actions: raise, quit, next, previous, toggle, stop, seek(mp), volume(0–1), shuffle(be), repeat(be)."""
        super().__init__(parent)
        self.state, self.position, self.actions = state, position, actions
        self._sent: dict = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(UPDATE_DELAY)
        self._timer.timeout.connect(self._send)
        self._root, self._player = _Root(self), _Player(self)
        self._bus = QDBusConnection.sessionBus()
        self._service = ""
        if not self._bus.registerObject(PATH, self):
            LOG.info("MPRIS: a D-Bus nem érhető el, az asztal médiavezérlője nem látja a programot")
            return
        for name in (SERVICE, f"{SERVICE}.instance{os.getpid()}"):  # a másodikat, ha már fut egy példány
            if self._bus.registerService(name):
                self._service = name
                break

    def update(self) -> None:
        """Valami változhatott: hamarosan kiküldi, ami tényleg más lett."""
        if self._service and not self._timer.isActive():
            self._timer.start()

    @staticmethod
    def _comparable(value):
        if isinstance(value, dict):  # a QDBusObjectPath nem tartalom szerint hasonlít
            return {k: v.path() if isinstance(v, QDBusObjectPath) else v for k, v in value.items()}
        return value

    def _send(self) -> None:
        state = self.state()
        now = {k: self._comparable(v) for k, v in state.items()}
        changed = {k: state[k] for k, v in now.items() if k not in self._sent or self._sent[k] != v}
        self._sent = now
        if not changed:
            return
        msg = QDBusMessage.createSignal(PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged")
        invalidated = QDBusArgument()  # az üres Python-lista típusa nem egyértelmű; ez biztosan „as”
        invalidated.beginArray(QMetaType(QMetaType.QString))
        invalidated.endArray()
        msg.setArguments([PLAYER, changed, invalidated])
        self._bus.send(msg)

    def seeked(self, seconds: float) -> None:
        if self._service:
            self._player.Seeked.emit(_us(seconds))

    def shutdown(self) -> None:
        self._timer.stop()
        if self._service:
            self._bus.unregisterService(self._service)
            self._service = ""
        self._bus.unregisterObject(PATH)
