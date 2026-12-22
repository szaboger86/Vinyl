"""Közös alap: Qt-alkalmazás, várakozás feltételre, és a lejátszó utánzott mpv-vel."""

import time
import types
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from player import engine
from tests.fake_mpv import FakeMPV

APP = QApplication.instance() or QApplication([])


def wait_until(condition, seconds: float = 2.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        APP.processEvents()
        if condition():
            return True
        time.sleep(0.002)
    return False


def spin(ms: int) -> None:
    wait_until(lambda: False, ms / 1000)


class AudioTestCase(unittest.TestCase):
    """A várakozások rövidítve; a rendszer hangkezelőjéhez (pactl) semmi sem nyúl."""

    def setUp(self) -> None:
        for patcher in (
            mock.patch.object(engine, "mpv", types.SimpleNamespace(MPV=FakeMPV)),
            mock.patch.object(engine, "SWITCH_WATCH", 60),
            mock.patch.object(engine, "SWITCH_RETRY_DELAY", 20),
            mock.patch.object(engine, "STATE_LOG_DELAY", 10),
            mock.patch.object(engine, "SWITCH_RETRIES", {"alsa": 4, "default": 2}),
            mock.patch.object(engine.shutil, "which", lambda _name: None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_player(self):
        player = engine.Player()
        self.addCleanup(player.shutdown)
        self.log: list[tuple] = []
        for name in ("failed", "output_failed", "output_status", "bitstream_failed", "safety_pause"):
            getattr(player, name).connect(lambda *args, n=name: self.log.append((n, *args)))
        return player, player._mpv

    def names(self) -> list[str]:
        return [entry[0] for entry in self.log]

    def start(self, player, path: str) -> None:
        player.play(path)
        self.assertTrue(wait_until(lambda: player._mpv.current_ao), f"nem szólalt meg: {path}")
