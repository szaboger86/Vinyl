"""Hol tárolja a program az adatait: csatornánként (APP_ID) külön helyen.

A dev, a preview és a stabil változat így nem nyúl egymás zenetárához és beállításaihoz.
"""

import os
from pathlib import Path

from PySide6.QtCore import QSettings

from app_version import APP_ID


def _xdg(var: str, default: Path) -> Path:
    return Path(os.environ.get(var) or default) / APP_ID


DATA_DIR = _xdg("XDG_DATA_HOME", Path.home() / ".local" / "share")  # zenetár-adatbázis
CACHE_DIR = _xdg("XDG_CACHE_HOME", Path.home() / ".cache")  # eldobható fájlok (értesítés-borítók)
LOG_DIR = _xdg("XDG_STATE_HOME", Path.home() / ".local" / "state")  # naplófájlok


def app_settings() -> QSettings:
    """A beállítások: ~/.config/<APP_ID>/settings.conf"""
    return QSettings(APP_ID, "settings")
