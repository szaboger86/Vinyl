"""Asztali értesítések: a rendszer sajátja (KDE és más freedesktop-asztal) vagy beépített kis ablak.

Natív: a `notify-send` programot hívja (libnotify-bin csomag). Az értesítés azonosítóját megjegyzi,
így az új az előzőt cseréli, nem halmozódik. Beépített: a `ui/notify_popup.py` külön folyamatban;
ha az nem indul el, a natív veszi át.
"""

import json
import logging
import os
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment

from app_version import APP_NAME
from ui import style
from ui.notify_popup import DEFAULT_POSITION, DEFAULT_STYLE, POSITIONS, STYLES

LOG = logging.getLogger("vinyl.ui")
POPUP = Path(__file__).with_name("notify_popup.py")
# esemény: (beállításkulcs, alapérték)
EVENTS = {
    "track": ("options/notify_track", True),
    "pause": ("notify/pause", True),
    "resume": ("notify/resume", True),
    "volume": ("notify/volume", False),
}
TIMEOUT, VOLUME_TIMEOUT = 5000, 1800  # ms


def enabled(settings, event: str) -> bool:
    key, default = EVENTS[event]
    return settings.value(key, default, type=bool)


def saved_style(settings) -> str:
    """A beépített értesítés választott megjelenése."""
    name = settings.value("notify/style", DEFAULT_STYLE)
    return name if name in STYLES else DEFAULT_STYLE


def saved_position(settings) -> str:
    """Hol jelenjen meg a beépített értesítés."""
    name = settings.value("notify/position", DEFAULT_POSITION)
    return name if name in POSITIONS else DEFAULT_POSITION


def popup_colors() -> dict:
    return {"bg": style.BG1, "border": style.BORDER, "title": style.TEXT0,
            "body": style.TEXT1, "accent": style.ACCENT}


class Notifier(QObject):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.builtin = False
        self.style, self.position = DEFAULT_STYLE, DEFAULT_POSITION
        self._id = 0
        self._next: list[str] | None = None
        self._proc = QProcess(self)
        self._proc.finished.connect(self._finished)
        self._popup: QProcess | None = None
        self._popup_failed = False
        self._last: tuple | None = None

    def configure(self, settings) -> None:
        self.builtin = settings.value("notify/type", "native") == "builtin"
        self.style, self.position = saved_style(settings), saved_position(settings)
        self._popup_failed = False
        if not self.builtin:
            self._stop_popup()

    def notify(self, title: str, body: str, icon_path: str = "", progress: int | None = None,
               transient: bool = False) -> bool:
        """Elküldi az értesítést. Hamis, ha egyik mód sem érhető el (ilyenkor más módot kell keresni).

        progress: 0–100 közti sáv (hangerő). transient: ne maradjon meg az értesítések előzményeiben."""
        if self.builtin and self._show_popup(title, body, icon_path, progress):
            return True
        return self._send_native(title, body, icon_path, progress, transient)

    def preview(self, builtin: bool, style_name: str, position: str, *content) -> bool:
        """Egy próbaértesítés a még nem mentett beállításokkal; a mentettek érvényben maradnak."""
        saved = self.builtin, self.style, self.position
        self.builtin, self.style, self.position = builtin, style_name, position
        self._popup_failed = False
        try:
            return self.notify(*content, transient=True)
        finally:
            self.builtin, self.style, self.position = saved

    # ---------- natív ----------
    def _send_native(self, title, body, icon_path, progress, transient) -> bool:
        if shutil.which("notify-send") is None:
            return False
        timeout = TIMEOUT if progress is None else VOLUME_TIMEOUT
        args = ["-a", APP_NAME, "-t", str(timeout), "-p"]  # -p: kiírja az értesítés azonosítóját
        if icon_path:
            args += ["-i", icon_path]
        if progress is not None:
            args += ["-h", f"int:value:{progress}"]
        if transient:
            args += ["-h", "boolean:transient:true"]
        self._next = [*args, "--", title, body]
        self._send_next()
        return True

    def _send_next(self) -> None:
        """Egyszerre egy notify-send fut, és mindig a legfrissebb következik: így az azonosító
        ismert, és gyors változásnál sem halmozódnak az értesítések."""
        if self._next is None or self._proc.state() != QProcess.NotRunning:
            return
        args, self._next = self._next, None
        if self._id:
            args = ["-r", str(self._id), *args]  # az előzőt cseréli
        self._proc.start("notify-send", args)

    def _finished(self, _code, _status) -> None:
        out = bytes(self._proc.readAllStandardOutput()).decode(errors="replace").strip()
        if out.isdigit():
            self._id = int(out)
        self._send_next()

    # ---------- beépített ----------
    def _show_popup(self, title, body, icon_path, progress) -> bool:
        if self._popup_failed or not os.environ.get("DISPLAY"):
            return False
        if self._popup is None:
            env = QProcessEnvironment.systemEnvironment()
            env.insert("QT_QPA_PLATFORM", "xcb")
            self._popup = QProcess(self)
            self._popup.setProcessEnvironment(env)
            self._popup.finished.connect(self._popup_ended)
            self._popup.errorOccurred.connect(self._popup_ended)
            self._popup.start(sys.executable, [str(POPUP)])
        self._last = (title, body, icon_path, progress, progress is not None)
        data = {"style": self.style, "position": self.position, "app": APP_NAME, "title": title, "body": body, "icon": icon_path, "progress": progress,
                "timeout": TIMEOUT if progress is None else VOLUME_TIMEOUT,
                "colors": popup_colors()}
        self._popup.write(json.dumps(data).encode() + b"\n")
        return True

    def _popup_ended(self, *_args) -> None:
        if self._popup is None:
            return
        error = bytes(self._popup.readAllStandardError()).decode(errors="replace").strip()
        LOG.warning("A beépített értesítés nem működik, helyette a rendszeré jelenik meg. %s", error[-500:])
        self._popup.deleteLater()
        self._popup, self._popup_failed = None, True
        self._send_native(*self._last)

    def _stop_popup(self) -> None:
        proc, self._popup = self._popup, None
        if proc is None:
            return
        proc.finished.disconnect(self._popup_ended)
        proc.errorOccurred.disconnect(self._popup_ended)
        proc.closeWriteChannel()  # erre kilép
        if not proc.waitForFinished(500):
            proc.kill()
            proc.waitForFinished(500)
        proc.deleteLater()

    def shutdown(self) -> None:
        """Kilépés előtt: a még futó notify-send folyamatot röviden megvárja."""
        self._next = None
        self._stop_popup()
        self._proc.finished.disconnect(self._finished)
        self._proc.waitForFinished(300)
