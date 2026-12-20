"""Naplózás: fájlba (forgatott), fejlesztői változatban a terminálba is; részletesség beállítható.

A program minden része a `vinyl` logger gyerekeit használja (`logging.getLogger("vinyl.player")`).
Az mpv saját üzenetei a `vinyl.mpv.<összetevő>` néven jönnek, a részletességüket külön lehet
állítani (az mpv-t a program kérésére csak ennyire beszédes).

Beállítások (QSettings, `log/…`): level, console, file, mpv_level.
"""

import logging
import logging.handlers
import platform
import sys
import threading
import time

from app_paths import LOG_DIR
from app_version import APP_CHANNEL, APP_ID, APP_NAME, APP_VERSION

LOG = logging.getLogger("vinyl")

# a beállításban használt nevek (megjelenítési névvel)
LEVELS = {"error": "Csak hibák", "warning": "Figyelmeztetések", "info": "Információ",
          "debug": "Részletes (debug)"}
MPV_LEVELS = {"no": "Nincs", "error": "Hibák", "warn": "Figyelmeztetések", "info": "Információ",
              "v": "Részletes", "debug": "Debug (nagyon sok)"}
_PY_LEVELS = {"error": logging.ERROR, "warning": logging.WARNING,
              "info": logging.INFO, "debug": logging.DEBUG}
# mpv naplószint → Python szint
_MPV_TO_PY = {"fatal": logging.CRITICAL, "error": logging.ERROR, "warn": logging.WARNING,
              "info": logging.INFO, "status": logging.INFO, "v": logging.DEBUG,
              "debug": logging.DEBUG, "trace": logging.DEBUG}

LOG_FILE = LOG_DIR / "vinyl.log"
IS_DEV = APP_ID.endswith("-dev")  # fejlesztői változat: alapból bőbeszédű, és a terminálba is ír

_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"

_level_filter: "_AppLevelFilter | None" = None
_console: logging.Handler | None = None
_file: logging.Handler | None = None
_mpv_level_hook = None  # függvény: az mpv naplószintjének átállítása futás közben


class _AppLevelFilter(logging.Filter):
    """Az alkalmazás szintje; az mpv üzenetei ettől függetlenül átmennek (azokat az mpv szűri)."""

    def __init__(self, level: int) -> None:
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.name.startswith("vinyl.mpv") or record.levelno >= self.level


class _ColorFormatter(logging.Formatter):
    COLORS = {logging.DEBUG: "\033[90m", logging.WARNING: "\033[33m",
              logging.ERROR: "\033[31m", logging.CRITICAL: "\033[1;31m"}

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        color = self.COLORS.get(record.levelno)
        return f"{color}{text}\033[0m" if color else text


def defaults() -> dict:
    return {"level": "debug" if IS_DEV else "info", "console": IS_DEV, "file": True,
            "mpv_level": "v" if IS_DEV else "warn"}


def _read(settings) -> dict:
    d = defaults()
    level = str(settings.value("log/level", d["level"]))
    mpv_level = str(settings.value("log/mpv_level", d["mpv_level"]))
    return {"level": level if level in LEVELS else d["level"],
            "console": settings.value("log/console", d["console"], type=bool),
            "file": settings.value("log/file", d["file"], type=bool),
            "mpv_level": mpv_level if mpv_level in MPV_LEVELS else d["mpv_level"]}


def setup(settings) -> None:
    """Induláskor: logger, kezelők, kivételek és Qt-üzenetek befogása, bevezető sorok."""
    LOG.setLevel(logging.DEBUG)  # a szűrést a kezelők szűrője végzi
    LOG.propagate = False
    apply(settings)
    _install_hooks()
    LOG.info("%s %s (%s) indul · Python %s · %s", APP_NAME, APP_VERSION, APP_CHANNEL,
             platform.python_version(), platform.platform())
    LOG.info("Napló: %s (szint: %s, terminál: %s, fájl: %s, mpv: %s)", LOG_FILE,
             _cfg["level"], "be" if _cfg["console"] else "ki",
             "be" if _cfg["file"] else "ki", _cfg["mpv_level"])


_cfg: dict = {}


def apply(settings) -> None:
    """A beállítások (újra)alkalmazása – futás közben is hívható."""
    global _level_filter, _console, _file, _cfg
    _cfg = _read(settings)
    for handler in (_console, _file):
        if handler is not None:
            LOG.removeHandler(handler)
            handler.close()
    _console = _file = None
    _level_filter = _AppLevelFilter(_PY_LEVELS[_cfg["level"]])

    if _cfg["console"]:
        _console = logging.StreamHandler(sys.stderr)
        fmt = _ColorFormatter if sys.stderr.isatty() else logging.Formatter
        _console.setFormatter(fmt(_FORMAT, _DATEFMT))
        _console.addFilter(_level_filter)
        LOG.addHandler(_console)
    if _cfg["file"]:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            _file = logging.handlers.RotatingFileHandler(
                LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
            _file.setFormatter(logging.Formatter(_FORMAT, _DATEFMT))
            _file.addFilter(_level_filter)
            LOG.addHandler(_file)
        except OSError as exc:  # nem írható a naplómappa: a program fusson tovább
            _file = None
            if _console is not None:
                LOG.error("A naplófájl nem nyitható meg (%s): %s", LOG_FILE, exc)
    if _mpv_level_hook is not None:
        _mpv_level_hook(mpv_level())


def mpv_level() -> str:
    return _cfg.get("mpv_level") or defaults()["mpv_level"]


def set_mpv_level_hook(hook) -> None:
    """A lejátszó ezzel kapja meg az mpv naplószint-változásait."""
    global _mpv_level_hook
    _mpv_level_hook = hook


# Ismétlődő mpv-üzenetek visszafogása: egy hibakör (pl. újra és újra megnyitott hangkimenet)
# ne töltse tele percek alatt a naplót, és ne szorítsa ki a forgatásnál a korábbi sorokat.
_REPEAT_WINDOW = 10.0  # mp
_REPEAT_MAX = 3        # ennyiszer írja ki ugyanazt az ablakon belül, utána csak számolja
_repeats: dict[tuple[str, str], list] = {}  # (összetevő, szöveg) -> [ablak kezdete, db, elnyomva]
_repeats_lock = threading.Lock()


def mpv_log_handler(level: str, component: str, message: str) -> None:
    """Az mpv üzeneteinek átvétele (az mpv szálából hívódik)."""
    text = message.rstrip()
    key = (component, text)
    now = time.monotonic()
    suppressed = 0
    with _repeats_lock:
        entry = _repeats.get(key)
        if entry is None or now - entry[0] > _REPEAT_WINDOW:
            suppressed = entry[2] if entry else 0
            _repeats[key] = [now, 1, 0]
            if len(_repeats) > 2000:  # a régi bejegyzések kidobása
                for k in [k for k, e in _repeats.items() if now - e[0] > _REPEAT_WINDOW]:
                    del _repeats[k]
        else:
            entry[1] += 1
            if entry[1] > _REPEAT_MAX:
                entry[2] += 1
                return
    logger = logging.getLogger(f"vinyl.mpv.{component}")
    py_level = _MPV_TO_PY.get(level, logging.INFO)
    if suppressed:
        logger.log(py_level, "(az előző %g mp-ben további %d-szer ismétlődött: %s)",
                   _REPEAT_WINDOW, suppressed, text)
    logger.log(py_level, text)


def _install_hooks() -> None:
    def excepthook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        LOG.critical("Kezeletlen kivétel", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    def thread_hook(args):
        LOG.critical("Kezeletlen kivétel a(z) %s szálban",
                     getattr(args.thread, "name", "?"),
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = excepthook
    threading.excepthook = thread_hook

    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler

        levels = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
                  QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
                  QtMsgType.QtFatalMsg: logging.CRITICAL}
        qt_log = logging.getLogger("vinyl.qt")
        qInstallMessageHandler(lambda mode, _ctx, msg: qt_log.log(levels.get(mode, logging.INFO), msg))
    except ImportError:
        pass
